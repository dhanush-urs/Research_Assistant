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

def _build_citations(graph: EvidenceGraphOutput) -> Tuple[Dict[str, int], str]:
    url_to_id = {}
    citation_lines = []
    
    sorted_sources = sorted(graph.source_nodes, key=lambda s: s.quality_score, reverse=True)
    
    for idx, source in enumerate(sorted_sources, 1):
        url_to_id[source.url] = idx
        domain = source.domain.replace("www.", "")
        citation_lines.append(
            f"[{idx}] {source.title} | {domain} | {source.source_type.capitalize()} | "
            f"Quality: {source.quality_score:.0f}/100\nURL: {source.url}"
        )
        
    return url_to_id, "\n\n".join(citation_lines)

def _format_findings(findings: List[ConsensusFinding], url_to_id: Dict[str, int]) -> str:
    if not findings:
        return "No findings identified in this category."
        
    blocks = []
    for f in findings:
        sup_ids = sorted({url_to_id[u] for u in f.supporting_sources if u in url_to_id})
        con_ids = sorted({url_to_id[u] for u in f.contradicting_sources if u in url_to_id})
        
        sup_str = ", ".join(f"[{i}]" for i in sup_ids) if sup_ids else "—"
        con_str = ", ".join(f"[{i}]" for i in con_ids) if con_ids else "—"
        
        blocks.append(
            f"**Finding:** {f.finding}\n"
            f"**Confidence:** {f.confidence}%\n"
            f"**Explanation:** {f.confidence_explanation}\n"
            f"**Supporting Evidence:** {sup_str}\n"
            f"**Opposing Evidence:** {con_str}"
        )
    return "\n\n".join(blocks)

async def _generate_section(title: str, prompt: str, claim_count: int, source_count: int, emit_cb: Callable) -> str:
    # 13. Auto-summarize if prompt exceeds context limits
    if len(prompt) > 25000:
        prompt = prompt[:25000] + "\n...[Content truncated for context limits]..."

    print(f"Writer prompt size={len(prompt)} chars claims={claim_count} sources={source_count}")
    
    start_time = time.time()
    
    async def fetch_section():
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content.strip()

    try:
        # 8. Increase OpenAI request timeout to 300s
        # 7. Add retry logic with exponential backoff
        content = await asyncio.wait_for(with_retries(fetch_section, max_retries=3, base_delay=2.0), timeout=300.0)
    except Exception as e:
        content = f"> ⚠ **Generation failed for {title}:** {str(e)}"
        if emit_cb:
            emit_cb("warning", f"Section '{title}' failed: {str(e)}", "log")
            
    end_time = time.time()
    duration = end_time - start_time
    print(f"Section '{title}' completed in {duration:.2f}s")
    
    return f"## {title}\n\n{content}\n\n"

async def run_writer(
    planner: PlannerOutput,
    fc_out: FactCheckOutput,
    analyst: AnalystOutput,
    consensus: ConsensusOutput,
    graph: EvidenceGraphOutput,
    emit_cb: Callable = None
) -> str:
    url_to_id, citation_text = _build_citations(graph)
    
    # 14. Hard token budgeting
    top_consensus = sorted(consensus.consensus_findings, key=lambda f: f.confidence, reverse=True)[:30]
    top_emerging = consensus.emerging_findings[:10]
    top_disputed = consensus.disputed_findings[:10]
    
    consensus_text = _format_findings(top_consensus, url_to_id)
    total_claims_passed = len(top_consensus) + len(top_emerging) + len(top_disputed)
    total_sources_passed = len(graph.source_nodes)
    
    # Define Sections for Map-Reduce
    sections_to_generate = []
    
    # 1. Executive Summary
    sections_to_generate.append({
        "title": "Executive Summary",
        "prompt": f"Write a 2-paragraph Executive Summary for research goal: '{planner.research_goal}'. Use these overarching conclusions:\n{chr(10).join(analyst.high_confidence_conclusions)}\nFocus on the bottom-line impact. Do not use markdown headers."
    })
    
    # 2. Evidence Review
    sections_to_generate.append({
        "title": "Evidence Review & Methodology",
        "prompt": f"Write a section explaining the methodology. We analyzed {total_sources_passed} sources and clustered {len(graph.claim_nodes)} claims into {len(graph.topic_nodes)} topics. Summarize the strength of the evidence base. Do not use markdown headers."
    })
    
    # 3. Topic-based Map-Reduce Sections (Top 3 Topics)
    top_topics = sorted(graph.topic_nodes, key=lambda t: len(t.name))[:3] # Heuristic for topic selection
    for idx, topic in enumerate(top_topics):
        sections_to_generate.append({
            "title": f"Topic Analysis: {topic.name.title()}",
            "prompt": f"Write an analytical section focusing on the topic '{topic.name}'. Use the following consensus findings to support your analysis. Include [N] citations where relevant.\n\nFindings:\n{consensus_text}\n\nStrict Rule: Only discuss aspects relevant to {topic.name}. Do not use markdown headers."
        })
        
    # 4. Key Findings & Trends
    sections_to_generate.append({
        "title": "Key Findings & Emerging Trends",
        "prompt": f"Write a section synthesizing these emerging trends:\n{chr(10).join(analyst.emerging_trends)}\nAnd these disputed findings:\n{_format_findings(top_disputed, url_to_id)}\nDo not use markdown headers."
    })
    
    # 5. Future Outlook
    sections_to_generate.append({
        "title": "Future Outlook & Gaps",
        "prompt": f"Write a section synthesizing the research gaps:\n{chr(10).join(analyst.research_gaps)}\nAnd future predictions:\n{chr(10).join(analyst.future_predictions)}\nDo not use markdown headers."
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
            emit_cb=emit_cb
        )
        
        full_report += section_content
        
        # 11. Streaming report generation (send partial report immediately)
        if emit_cb:
            emit_cb("info", full_report + "\n*(Generating next section...)*", "report")

    # Final section: Citations
    if emit_cb:
        emit_cb("running", "Compiling citations...", "progress")
        
    full_report += f"## Sources & Citations\n\n{citation_text}\n"
    
    if analyst.is_partial:
        warning = "> ⚠ **Note:** The meta-analysis was partially degraded due to provider limits.\n\n"
        full_report = warning + full_report

    return full_report
