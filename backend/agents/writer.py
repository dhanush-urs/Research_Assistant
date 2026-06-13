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
    FactCheckOutput,
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    ConsensusFinding,
    TopicNode
)
from config import settings
from utils.retries import with_retries

llm = get_llm(settings.writer_model, temperature=0.1)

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

def _format_findings(findings: List[ConsensusFinding], url_to_id: Dict[str, int]) -> str:
    if not findings:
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

async def _generate_section(title: str, prompt: str, claim_count: int, source_count: int, emit_cb: Callable, include_title: bool = True) -> str:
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
        content = f"> ⚠ **Generation failed for {title}:** {str(e)}"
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
    
    consensus_text = _format_findings(top_consensus, url_to_id)
    total_claims_passed = len(top_consensus) + len(top_emerging) + len(top_disputed)
    total_sources_passed = len(graph.source_nodes)
    
    sections_to_generate = []
    
    is_readiness_query = "readiness" in planner.research_goal.lower()
    
    # Common Instructions for ALL LLM prompts
    common_instruction = "\n\nCRITICAL INSTRUCTION: You MUST use inline citations for all claims in the format [[S12]]. Replace standard [1] references with the [[S#]] syntax directly matching the evidence blocks."
    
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
    else:
        # Standard Research Template
        sections_to_generate.append({
            "title": "Executive Summary",
            "prompt": f"Write a 2-paragraph Executive Summary for research goal: '{planner.research_goal}'. Use these overarching conclusions:\n{chr(10).join(analyst.high_confidence_conclusions)}\nFocus on the bottom-line impact. Do not use markdown headers." + common_instruction,
            "include_title": True
        })
        
        sections_to_generate.append({
            "title": "Evidence Review & Methodology",
            "prompt": f"Write a section explaining the methodology. We analyzed {total_sources_passed} sources and clustered {len(graph.claim_nodes)} claims into {len(graph.topic_nodes)} topics. Summarize the strength of the evidence base based on the actual source types (e.g. standards documents, industry reports). NEVER use biomedical terminology (e.g., 'randomized controlled trials', 'cohort studies') unless the query is explicitly medical. Do not use markdown headers." + common_instruction,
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
            
        sections_to_generate.append({
            "title": "Key Findings & Emerging Trends",
            "prompt": f"Write a section synthesizing these emerging trends:\n{chr(10).join(analyst.emerging_trends)}\nAnd these disputed findings:\n{_format_findings(top_disputed, url_to_id)}\nDo not use markdown headers." + common_instruction,
            "include_title": True
        })
        
        sections_to_generate.append({
            "title": "Future Outlook & Gaps",
            "prompt": f"Write a section synthesizing the research gaps:\n{chr(10).join(analyst.research_gaps)}\nAnd future predictions:\n{chr(10).join(analyst.future_predictions)}\nDo not use markdown headers." + common_instruction,
            "include_title": True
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
            claim_count=total_claims_passed,
            source_count=total_sources_passed,
            emit_cb=emit_cb,
            include_title=sec.get("include_title", True)
        )
        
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
        f"### Evidence Appendix\n\n{consensus_text}\n"
    )
        
    full_report += research_package
    
    if analyst.is_partial:
        warning = "> ⚠ **Note:** The meta-analysis was partially degraded due to provider limits.\n\n"
        full_report = warning + full_report

    return full_report
