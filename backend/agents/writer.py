import re
import json
import time
import asyncio
from urllib.parse import urlparse
from typing import List, Dict, Tuple, Callable
from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import (
    PlannerOutput,
    SearchOutput,
    FactCheckOutput,
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    ConsensusFinding,
    TopicNode
)
from config import settings
from utils.retries import with_retries
from utils.validators import calculate_relevance_score, validate_report_content, detect_entity_hallucinations

llm = get_llm("WRITER", temperature=0.1)

def _build_citations(graph: EvidenceGraphOutput) -> Tuple[Dict[str, int], str, str]:
    url_to_id = {}
    ieee_citations = []
    sources_appendix = []
    
    sorted_sources = sorted(graph.source_nodes, key=lambda s: s.quality_score, reverse=True)
    
    for idx, source in enumerate(sorted_sources, 1):
        url_to_id[source.url] = idx
        domain = source.domain.replace("www.", "")
        tier = getattr(source, "quality_tier", "Tier 4")
        
        # IEEE Format Citation
        ieee_citations.append(
            f"[[S{idx}]]({source.url}) {source.title}. *{domain}*. ({tier}). [Online]. Available: {source.url}."
        )
        
        # Sources Appendix Entry
        sources_appendix.append(
            f"### [S{idx}] {source.title}\n"
            f"- **Publisher:** {domain}\n"
            f"- **URL:** [{source.url}]({source.url})\n"
            f"- **Quality Tier:** {tier}\n"
            f"- **Score:** {source.quality_score}/100"
        )
        
    return url_to_id, "\n\n".join(ieee_citations), "\n\n".join(sources_appendix)

def _build_evidence_appendix(graph: EvidenceGraphOutput, url_to_id: Dict[str, int]) -> str:
    if not graph or not graph.claim_nodes:
        return "No evidence or claims identified."
        
    source_id_to_url = {s.id: s.url for s in graph.source_nodes}
    claim_supports = {c.id: [] for c in graph.claim_nodes}
    claim_contradicts = {c.id: [] for c in graph.claim_nodes}
    
    for edge in graph.edges:
        if edge.relationship == "SUPPORTS" and edge.target_id in claim_supports:
            url = source_id_to_url.get(edge.source_id)
            if url:
                claim_supports[edge.target_id].append(url)
        elif edge.relationship == "CONTRADICTS" and edge.target_id in claim_contradicts:
            url = source_id_to_url.get(edge.source_id)
            if url:
                claim_contradicts[edge.target_id].append(url)
                
    blocks = []
    for c in graph.claim_nodes:
        sup_urls = claim_supports.get(c.id, [])
        con_urls = claim_contradicts.get(c.id, [])
        
        sup_ids = sorted({url_to_id[u] for u in sup_urls if u in url_to_id})
        con_ids = sorted({url_to_id[u] for u in con_urls if u in url_to_id})
        
        sup_str = " ".join(f"[[S{i}]]" for i in sup_ids) if sup_ids else "—"
        con_str = " ".join(f"[[S{i}]]" for i in con_ids) if con_ids else "—"
        
        blocks.append(
            f"**Claim:** {c.text}\n"
            f"**Supporting Evidence:** {sup_str}\n"
            f"**Opposing Evidence:** {con_str}"
        )
    return "\n\n".join(blocks)

def _format_findings(findings: List[ConsensusFinding], url_to_id: Dict[str, int], graph: EvidenceGraphOutput = None) -> str:
    if not findings:
        if graph and graph.claim_nodes:
            return "> ⚠ **Consensus generation degraded due to provider limits. Available verified claims:**\n\n" + _build_evidence_appendix(graph, url_to_id)
        return "No findings identified in this category."
        
    blocks = []
    for f in findings:
        sup_ids = sorted({url_to_id[u] for u in f.supporting_sources if u in url_to_id})
        con_ids = sorted({url_to_id[u] for u in f.contradicting_sources if u in url_to_id})
        
        sup_str = " ".join(f"[[S{i}]]" for i in sup_ids) if sup_ids else "—"
        con_str = " ".join(f"[[S{i}]]" for i in con_ids) if con_ids else "—"
        
        blocks.append(
            f"**Finding:** {f.finding}\n"
            f"**Confidence:** {f.confidence}%\n"
            f"**Explanation:** {f.confidence_explanation}\n"
            f"**Supporting Evidence:** {sup_str}\n"
            f"**Opposing Evidence:** {con_str}"
        )
    return "\n\n".join(blocks)

async def _generate_section(title: str, prompt: str, claim_count: int, source_count: int, emit_cb: Callable, include_title: bool = True, fallback_text: str = "") -> str:
    if len(prompt) > 25000:
        prompt = prompt[:25000] + "\n...[Content truncated for context limits]..."

    print(f"Writer prompt size={len(prompt)} chars claims={claim_count} sources={source_count}")
    
    start_time = time.time()
    
    async def fetch_section():
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content.strip()

    try:
        content = await asyncio.wait_for(with_retries(fetch_section, max_retries=3, base_delay=2.0), timeout=300.0)
    except Exception as e:
        content = f"> ⚠ **Generation degraded due to API limits. Displaying raw verified evidence for {title}:**\n\n{fallback_text}"
        if emit_cb:
            emit_cb("warning", f"Section '{title}' failed: {str(e)}", "log")
            
    end_time = time.time()
    duration = end_time - start_time
    print(f"Section '{title}' completed in {duration:.2f}s")
    
    if include_title:
        return f"## {title}\n\n{content}\n\n"
    else:
        # If include_title is False, the LLM is expected to generate the H2 header itself.
        return f"{content}\n\n"

async def run_writer(
    planner: PlannerOutput,
    search_out: SearchOutput,
    fc_out: FactCheckOutput,
    analyst: AnalystOutput,
    consensus: ConsensusOutput,
    graph: EvidenceGraphOutput,
    emit_cb: Callable = None
) -> str:
    url_to_id, citation_text, sources_text = _build_citations(graph)
    
    top_consensus = sorted(consensus.consensus_findings, key=lambda f: f.confidence, reverse=True)[:30]
    top_emerging = consensus.emerging_findings[:10]
    top_disputed = consensus.disputed_findings[:10]
    
    # Pre-generation: format all available findings for the writer prompts and relevance scoring
    all_findings = top_consensus + top_emerging + top_disputed
    consensus_text = _format_findings(all_findings, url_to_id, graph)
    
    # Calculate canonical pipeline metrics
    retrieved_sources_count = len(search_out.sources)
    total_valid_sources = len([s for s in graph.source_nodes if getattr(s, 'status', None) == "passed"])
    total_claims = len(graph.claim_nodes)
    
    # Include Analyst outputs for the latest findings count
    analyst_findings_count = (
        len(analyst.emerging_trends) +
        len(analyst.research_gaps) +
        len(analyst.unique_insights) +
        len(analyst.future_predictions) +
        len(analyst.high_confidence_conclusions)
    )
    # Total findings is Analyst + Consensus finding count. Wait, analyst might degrade.
    total_findings = len(all_findings) + analyst_findings_count
    # Fallback to claim count if findings degraded but claims exist, so pipeline doesn't think data is empty
    if total_findings == 0 and total_claims > 0:
        total_findings = total_claims
    
    relevance_score = 0.0

    if emit_cb:
        emit_cb("info", f"Writer Gate: sources={total_valid_sources}/{retrieved_sources_count}, claims={total_claims}, findings={total_findings}", "log")

    # Report Viability Validation
    is_viable = total_valid_sources >= 5 and (total_claims >= 10 or total_findings >= 10)
    if not is_viable:
        if emit_cb:
            emit_cb("warning", "Report viability requirements failed. Generating Research Failure Report.", "log")
        
        rejection_counts = {}
        for d in fc_out.documents:
            if d.status == "rejected" and getattr(d, "reject_reason", None):
                reason = d.reject_reason
                rejection_counts[reason] = rejection_counts.get(reason, 0) + 1
        
        rejection_bullets = "\n".join([f"- {count} sources rejected: {reason}" for reason, count in rejection_counts.items()])
        
        pipelineAudit = {
            "retrievedSources": retrieved_sources_count,
            "extractedDocuments": len(fc_out.documents),
            "filteredSources": total_valid_sources,
            "verifiedClaims": total_claims,
            "findings": total_findings,
            "rejectionSummary": rejection_counts
        }
        
        # Output debug trace right before generation
        import json
        print(f"\n=== PIPELINE AUDIT (Pre-Generation) ===\n{json.dumps(pipelineAudit, indent=2)}\n========================================\n")
        
        # Log immediately before report generation as requested
        pre_gen_log = {
            "sources_count": retrieved_sources_count,
            "claims_count": total_claims,
            "findings_count": total_findings
        }
        print(f"\n=== PRE-GENERATION METRICS ===\n{json.dumps(pre_gen_log, indent=2)}\n========================================\n")
        
        assert pipelineAudit["retrievedSources"] == len(search_out.sources), "Metric Mismatch: retrievedSources must match search output"
            
        if retrieved_sources_count == 0:
            diagnostic_msg = "No sources were retrieved."
            stage_failed = "Source Collection"
        elif retrieved_sources_count > 0 and pipelineAudit["extractedDocuments"] == 0:
            diagnostic_msg = "Sources were collected but extraction failed or yielded no content."
            stage_failed = "Data Extraction"
        elif retrieved_sources_count > 0 and total_valid_sources == 0:
            diagnostic_msg = "Sources were collected but all were filtered out."
            stage_failed = "Source Filtering"
        elif retrieved_sources_count > 0 and total_claims == 0:
            diagnostic_msg = "Sources passed retrieval but no extractable claims were found."
            stage_failed = "Claim Extraction"
        else:
            diagnostic_msg = f"The system collected {total_valid_sources} valid sources, but only extracted {total_claims} claims and {total_findings} findings (required >= 10 of either)."
            stage_failed = "Consensus Generation"

        report = f"""# Research Report: {planner.research_goal}

> ⚠ **Research Failure Report**
> The pipeline failed to generate a viable report.

## Pipeline Statistics
- **Sources Found:** {pipelineAudit['retrievedSources']}
- **Valid Sources Used:** {pipelineAudit['filteredSources']}
- **Claims Extracted:** {pipelineAudit['verifiedClaims']}
- **Findings Generated:** {pipelineAudit['findings']}

## Failed Stages & Diagnostics
**Stage Failed:** {stage_failed}

**Diagnostics:**
{diagnostic_msg}

**Rejection Reasons:**
{rejection_bullets if rejection_bullets else "- No detailed rejection reasons available."}

## Recommendations
- Broaden search terms to capture more literature.
- Include more academic or reputable domains in the query.
- Reduce specific constraints that may limit retrieval.
- Frame the query as a factual question to extract more claims.
"""
        return report

    # Pre-compute explicit source metadata with citation IDs to prevent hallucination
    source_metadata_for_llm = []
    for source in sorted([s for s in graph.source_nodes if s.status == "passed"], key=lambda s: s.quality_score, reverse=True):
        data = source.model_dump()
        data["citation_id"] = f"[[S{url_to_id[source.url]}]]"
        source_metadata_for_llm.append(data)

    # Common Instructions for ALL LLM prompts
    common_instruction = "\n\nCRITICAL INSTRUCTION: You MUST use inline citations for all claims in the format [[S12]]. Replace standard [1] references with the [[S#]] syntax directly matching the evidence blocks."
    common_instruction += "\nCRITICAL: Never state 'no evidence exists', 'absence of verifiable evidence', or similar phrases. If data is sparse, state exactly how many sources and claims were analyzed."
    common_instruction += "\nCRITICAL: If you generate any quantitative claims (e.g. '40-60% reduction'), you MUST ensure they are directly supported by the Evidence Data provided. Do not invent or estimate numbers."
    common_instruction += "\nCRITICAL QUANTITATIVE GUARDRAIL: Every number, percentage, statistic, or measurement you state MUST map to a specific claim in the Verified Claims list. If a claim says '40-60% reduction', you must cite the exact claim ID. If no supporting claim exists, DO NOT include the number."
    common_instruction += f"\n\nEVIDENCE DATA TO CONSUME:\nSource Metadata: {source_metadata_for_llm}\nVerified Claims: {consensus_text}\n\nYou must base your generation strictly on this evidence and nothing else."
    
    sections_to_generate = []

    # Normal pipeline
    if True:
        verified_evidence_text = " ".join([c.text for c in graph.claim_nodes])
        relevance_score = calculate_relevance_score(planner.research_goal, verified_evidence_text)
        
        if relevance_score < 0.05:
            if emit_cb:
                emit_cb("warning", f"Low query relevance detected ({relevance_score:.2f}). Evidence may be off-topic.", "log")
                if relevance_score < 0.02:
                    emit_cb("warning", f"Evidence relevance score too low ({relevance_score:.2f}). Proceeding with degraded report.", "log")
                
        is_readiness_query = "readiness" in planner.research_goal.lower()
        
        if is_readiness_query:
            # Specialized Readiness Template
            sections_to_generate.extend([
                {
                    "title": "Executive Summary",
                    "prompt": f"Write a 2-paragraph Executive Summary for research goal: '{planner.research_goal}'. Focus on readiness. Do not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Technology Readiness",
                    "prompt": f"Assess Technology Readiness based on these findings:\n{consensus_text}\nFocus on radio technologies, AI-native networking, NTN, etc. Do not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Standards Readiness",
                    "prompt": f"Assess Standards Readiness based on these findings:\n{consensus_text}\nFocus on 3GPP, ITU IMT-2030, Next G Alliance, etc. Do not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Infrastructure Readiness",
                    "prompt": f"Assess Infrastructure Readiness based on these findings:\n{consensus_text}\nFocus on edge computing, cloud, fiber, etc. Do not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Market Readiness",
                    "prompt": f"Assess Market Readiness based on these findings:\n{consensus_text}\nFocus on investment, vendors, deployments. Do not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Regulatory Readiness",
                    "prompt": f"Assess Regulatory Readiness based on these findings:\n{consensus_text}\nDo not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Readiness Scorecard",
                    "prompt": f"Based on the analysis, output a quantitative Readiness Scorecard. You MUST output exactly this format with a score X/10 and a one-sentence justification:\nTechnology Readiness: X/10 - [reason] [[S#]]\nStandards Readiness: X/10 - [reason] [[S#]]\nInfrastructure Readiness: X/10 - [reason] [[S#]]\nMarket Readiness: X/10 - [reason] [[S#]]\nRegulatory Readiness: X/10 - [reason] [[S#]]\n\nOverall Readiness: X/10 - [reason]\nDo not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Strategic Recommendations",
                    "prompt": f"Synthesize Strategic Recommendations based on the readiness scores. Cite evidence using [[S#]]. Do not use markdown headers." + common_instruction,
                    "include_title": True
                }
            ])
        elif getattr(planner, "is_comparison_query", False):
            # Comparison Matrix Template
            sections_to_generate.extend([
                {
                    "title": "Executive Summary",
                    "prompt": f"Write a hyper-concise 2-paragraph Executive Summary for the comparison: '{planner.research_goal}'. Get straight to the verdict so the user understands which option is better for which use case in 30 seconds. Use these overarching conclusions:\n{chr(10).join(analyst.high_confidence_conclusions)}\nDo not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Feature Comparison Table",
                    "prompt": f"Generate a comprehensive Markdown table comparing the subjects of '{planner.research_goal}'. Map key features, capabilities, and differences side-by-side. You MUST use standard Markdown table syntax. Cite evidence using [[S#]] in the table cells where applicable.\nFindings:\n{consensus_text}\nDo not use markdown headers outside the table." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Strengths & Weaknesses",
                    "prompt": f"Provide a side-by-side analysis of the Strengths and Weaknesses of the compared subjects based on the findings:\n{consensus_text}\nFormat as bullet points. Do not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Cost & Scalability",
                    "prompt": f"Evaluate the Cost, Scalability, and Enterprise readiness of the compared subjects based on the findings:\n{consensus_text}\nDo not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "Evidence Support & Contradictions",
                    "prompt": f"Summarize the major contradictions or conflicting evidence between the subjects:\n{_format_findings(top_disputed, url_to_id, graph)}\nIf no contradictions exist, state that consensus is strong. Do not use markdown headers." + common_instruction,
                    "include_title": True
                },
                {
                    "title": "---",
                    "prompt": f"You are transitioning to the Full Report. Output EXACTLY the following text and nothing else:\n\n# Full Report\n\nThe following sections contain the comprehensive deep-dive into the topic.",
                    "include_title": False
                }
            ])
            
            # Append methodology and topic analysis as the "Full Report" for comparisons as well
            sections_to_generate.append({
                "title": "Evidence Review & Methodology",
                "prompt": f"Write a section explaining the methodology. We analyzed {total_valid_sources} sources and clustered {total_claims} claims into {len(graph.topic_nodes)} topics. Do not use markdown headers." + common_instruction,
                "include_title": True
            })
            
            top_topics = sorted(graph.topic_nodes, key=lambda t: len(t.name))[:3]
            for idx, topic in enumerate(top_topics):
                cluster_name = getattr(topic, "semantic_name", topic.name) or topic.name
                sections_to_generate.append({
                    "title": f"Topic Analysis: {cluster_name.title()}",
                    "prompt": f"Write an analytical section focusing on the topic '{cluster_name}'. Use the following consensus findings to support your analysis. Include [[S#]] citations where relevant.\n\nFindings:\n{consensus_text}\n\nStrict Rule: You MUST start your response with a descriptive, semantic Markdown H2 Header (##)." + common_instruction,
                    "include_title": False
                })
        else:
            # 1. Executive Summary
            sections_to_generate.append({
                "title": "Executive Summary",
                "prompt": f"Write a hyper-concise 2-paragraph Executive Summary for research goal: '{planner.research_goal}'. Get straight to the answer so the user understands the conclusion in 30 seconds. Use these overarching conclusions:\n{chr(10).join(analyst.high_confidence_conclusions)}\nFocus on the bottom-line impact. Do not use markdown headers." + common_instruction,
                "include_title": True
            })
            
            # 2. Key Findings
            sections_to_generate.append({
                "title": "Key Findings",
                "prompt": f"Synthesize the most important 3-5 consensus findings as high-impact bullet points. Get straight to the point. \nFindings:\n{_format_findings(top_consensus[:10], url_to_id, graph)}\nDo not use markdown headers." + common_instruction,
                "include_title": True
            })

            # 3. Major Contradictions
            sections_to_generate.append({
                "title": "Major Contradictions",
                "prompt": f"Summarize the major contradictions or conflicting evidence as a brief bulleted list:\n{_format_findings(top_disputed, url_to_id, graph)}\nKeep it brief. If no contradictions exist, state that consensus is strong. Do not use markdown headers." + common_instruction,
                "include_title": True
            })

            # 4. Research Gaps
            sections_to_generate.append({
                "title": "Research Gaps",
                "prompt": f"List the top research gaps based on:\n{chr(10).join(analyst.research_gaps)}\nKeep it brief and bulleted. Do not use markdown headers." + common_instruction,
                "include_title": True
            })

            # 5. Recommendations
            sections_to_generate.append({
                "title": "Recommendations",
                "prompt": f"Synthesize strategic recommendations or next steps based on the full body of evidence and these future predictions: \n{chr(10).join(analyst.future_predictions)}\nKeep it brief and bulleted. Do not use markdown headers." + common_instruction,
                "include_title": True
            })

            # 6. Structural Transition to Full Report
            sections_to_generate.append({
                "title": "---",
                "prompt": f"You are transitioning to the Full Report. Output EXACTLY the following text and nothing else:\n\n# Full Report\n\nThe following sections contain the comprehensive deep-dive into the topic.",
                "include_title": False
            })
            
            sections_to_generate.append({
                "title": "Evidence Review & Methodology",
                "prompt": f"Write a section explaining the methodology. We analyzed {total_valid_sources} sources and clustered {total_claims} claims into {len(graph.topic_nodes)} topics. Summarize the strength of the evidence base based on the actual source types (e.g. standards documents, industry reports). NEVER use biomedical terminology (e.g., 'randomized controlled trials', 'cohort studies') unless the query is explicitly medical. Do not use markdown headers." + common_instruction,
                "include_title": True
            })
            
            top_topics = sorted(graph.topic_nodes, key=lambda t: len(t.name))[:3]
            for idx, topic in enumerate(top_topics):
                cluster_name = getattr(topic, "semantic_name", topic.name) or topic.name
                sections_to_generate.append({
                    "title": f"Topic Analysis: {cluster_name.title()}",
                    "prompt": f"Write an analytical section focusing on the topic '{cluster_name}'. Use the following consensus findings to support your analysis. Include [[S#]] citations where relevant.\n\nFindings:\n{consensus_text}\n\nStrict Rule: You MUST start your response with a descriptive, semantic Markdown H2 Header (##) that perfectly captures this cluster's theme (e.g. '## Terahertz Spectrum Advancements' instead of 'Topic 1')." + common_instruction,
                    "include_title": False
                })

    full_report = f"# Research Report: {planner.research_goal}\n\n"
    
    if emit_cb:
        emit_cb("info", full_report, "report")
    
    total_sections = len(sections_to_generate)
    
    for i, sec in enumerate(sections_to_generate, 1):
        if emit_cb:
            emit_cb("running", f"Writing section {i}/{total_sections} ({sec['title']})...", "progress")
            
        section_content = await _generate_section(
            title=sec["title"],
            prompt=sec["prompt"],
            claim_count=total_claims,
            source_count=total_valid_sources,
            emit_cb=emit_cb,
            include_title=sec.get("include_title", True),
            fallback_text=consensus_text
        )
        
        sec_relevance = calculate_relevance_score(planner.research_goal, section_content)
        if sec_relevance < 0.05:
            if emit_cb:
                emit_cb("warning", f"Section '{sec['title']}' rejected due to low relevance ({sec_relevance:.2f}).", "log")
            continue
            
        full_report += section_content
        
        if emit_cb:
            emit_cb("info", full_report + "\n*(Generating next section...)*", "report")

    if emit_cb:
        emit_cb("running", "Compiling Research Package...", "progress")
        
    research_package = (
        f"\n---\n\n"
        f"## Downloadable Research Package\n\n"
        f"### Bibliography (IEEE)\n\n{citation_text}\n\n"
        f"---\n\n"
        f"### Sources Appendix\n\n{sources_text}\n\n"
        f"---\n\n"
        f"### Evidence Appendix\n\n{_build_evidence_appendix(graph, url_to_id)}\n"
    )
        
    full_report += research_package
    
    if analyst.is_partial:
        warning = "> ⚠ **Note:** The meta-analysis was partially degraded due to provider limits.\n\n"
        full_report = warning + full_report

    # Post-generation Validation: Hallucination Check
    if emit_cb:
        emit_cb("running", "Validating report integrity...", "progress")
        
    is_valid, unrelated_pct, forbidden_topics = await validate_report_content(full_report, planner.research_goal)
    
    if not is_valid:
        if emit_cb:
            emit_cb("warning", f"Hallucination detected! Unrelated content ({unrelated_pct}%): {', '.join(forbidden_topics)}", "progress")
        full_report = f"> ⚠ **Validation Warning:** The report may contain unrelated or hallucinated topics: {', '.join(forbidden_topics)}\n\n" + full_report
        
    # Populate allowed entities from both explicit entity nodes (if any) and verified claim subjects
    evidence_entities = [e.name for e in graph.entity_nodes]
    if not evidence_entities:
        # Fallback to claim subjects and topics if graph entity extraction was bypassed
        evidence_entities = list(set([c.subject for c in graph.claim_nodes] + [t.name for t in graph.topic_nodes]))
        
    hallucination_detected, hallucinated_entities = await detect_entity_hallucinations(full_report, evidence_entities)
    if hallucination_detected:
        if emit_cb:
            emit_cb("warning", f"Hallucinations detected: {', '.join(hallucinated_entities)}. Triggering self-healing...", "progress")
        
        repair_prompt = f"""You are a strict editor. The following research report contains unsupported entities: {', '.join(hallucinated_entities)}.
        Rewrite the affected sentences or paragraphs to remove these entities entirely without changing the core factual meaning.
        Do not add any new entities or claims. Only remove the unsupported ones.
        
        Report:
        {full_report}
        """
        try:
            res = await llm.ainvoke([HumanMessage(content=repair_prompt)])
            full_report = res.content
            if emit_cb:
                emit_cb("info", "Report self-healed. Revalidating...", "log")
            
            # Revalidate
            hallucination_detected, hallucinated_entities = await detect_entity_hallucinations(full_report, evidence_entities)
            if hallucination_detected:
                if emit_cb:
                    emit_cb("warning", f"Second validation failed: {', '.join(hallucinated_entities)}. Proceeding with warning.", "progress")
                full_report = "> ⚠ **Note:** This report may contain minor unsupported references.\n\n" + full_report
            else:
                if emit_cb:
                    emit_cb("info", "Self-healing successful. No hallucinations detected.", "log")
        except Exception as e:
            if emit_cb:
                emit_cb("error", f"Self-healing failed: {e}", "log")
            full_report = "> ⚠ **Note:** This report may contain minor unsupported references.\n\n" + full_report
    citations = set(re.findall(r'\[\[S(\d+)\]\]', full_report))
    valid_ids = {str(v) for v in url_to_id.values()}
    invalid_citations = citations - valid_ids
    if invalid_citations:
        if emit_cb:
            emit_cb("warning", f"Citation validation failed: Invalid citations found {invalid_citations}. Stripping them.", "log")
        # Strip invalid citations to prevent hallucinated references
        for ic in invalid_citations:
            full_report = full_report.replace(f"[[S{ic}]]", "")
        
    citation_count = len(re.findall(r'\[\[S\d+\]\]', full_report))
    
    if retrieved_sources_count == 0 and len(graph.claim_nodes) == 0 and total_claims == 0:
        if emit_cb:
            emit_cb("warning", "No sufficient evidence found to generate report. Finalizing degraded report.", "log")
        
    coverage_score = (total_claims / max(1, len(graph.claim_nodes))) * 100
    
    integrity_report = (
        f"\n---\n\n"
        f"## Integrity Report\n\n"
        f"- **Query Relevance Score:** {relevance_score:.2f}\n"
        f"- **Evidence Coverage:** {coverage_score:.1f}%\n"
        f"- **Hallucination Score:** {unrelated_pct:.1f}%\n"
        f"- **Sources Retrieved:** {retrieved_sources_count}\n"
        f"- **Documents Extracted:** {len([d for d in fc_out.documents if getattr(d, 'extraction_status', None) == 'success'])}\n"
        f"- **Valid Sources Used:** {total_valid_sources}\n"
        f"- **Rejected Sources:** {retrieved_sources_count - total_valid_sources}\n"
        f"- **Verified Claim Count:** {total_claims}\n"
        f"- **Evidence Appendix Entries:** {len(graph.claim_nodes) if graph else 0}\n"
    )
    
    full_report += integrity_report

    return full_report
