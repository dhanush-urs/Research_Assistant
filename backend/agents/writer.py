import re
import json
from urllib.parse import urlparse
from typing import List, Dict, Tuple
from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import (
    PlannerOutput,
    FactCheckOutput,
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    ConsensusFinding
)
from config import settings

llm = get_llm(settings.writer_model, temperature=0.1)

def _build_citations(graph: EvidenceGraphOutput) -> Tuple[Dict[str, int], str]:
    """
    Phase 11: Deterministic Source Citation System.
    Builds a unique [1], [2] index for every source in the graph.
    """
    url_to_id = {}
    citation_lines = []
    
    # Sort sources by quality score to put best sources first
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
            + (f"\n**Conflict Note:** {getattr(f, 'opposing_evidence', '')}" if hasattr(f, 'opposing_evidence') else "")
        )
    return "\n\n---\n\n".join(blocks)

async def run_writer(
    planner: PlannerOutput,
    fc_out: FactCheckOutput,
    analyst: AnalystOutput,
    consensus: ConsensusOutput,
    graph: EvidenceGraphOutput
) -> str:
    """
    Phase 9: Strict Writer Redesign.
    Constructs the exact report sections algorithmically where possible, 
    and uses LLM only for stylistic weaving.
    """
    url_to_id, citation_text = _build_citations(graph)
    
    consensus_text = _format_findings(consensus.consensus_findings, url_to_id)
    emerging_text = _format_findings(consensus.emerging_findings, url_to_id)
    disputed_text = _format_findings(consensus.disputed_findings, url_to_id)
    
    trends_text = "\n".join(f"- {t}" for t in analyst.emerging_trends) or "- None identified."
    gaps_text = "\n".join(f"- {g}" for g in analyst.research_gaps) or "- None identified."
    predictions_text = "\n".join(f"- {p}" for p in analyst.future_predictions) or "- None identified."
    conclusions_text = "\n".join(f"- {c}" for c in analyst.high_confidence_conclusions) or "- None identified."
    
    avg_quality = sum(s.quality_score for s in graph.source_nodes) / len(graph.source_nodes) if graph.source_nodes else 0.0
    
    partial_warning = (
        "\n> ⚠ **Note:** The meta-analysis was partially degraded due to provider limits. "
        "The primary findings below remain fully robust and algorithmically verified.\n\n"
        if analyst.is_partial else ""
    )
    
    prompt = f"""You are a senior technical writer. You MUST strictly follow the format below.
Do not invent any facts, findings, or sections. Use only the evidence provided.

STRICT RULES:
- Use [N] citation numbers exactly as they appear in the findings blocks.
- Do NOT output raw URLs or UUIDs anywhere except the final Sources section.
- Write in a professional, academic tone.

REQUIRED SECTIONS:
# Executive Summary
(Write a 2-paragraph summary combining the Goal and the overall confidence)

# Research Overview
(Summarize the scope: {len(graph.source_nodes)} sources analyzed, {len(graph.topic_nodes)} topic clusters formed, Average Source Quality: {avg_quality:.1f}/100)

# Major Findings
(Synthesize the most important points from the consensus findings below)

# Consensus Findings
(Re-format the consensus blocks provided below cleanly. Keep the citations!)

# Emerging Trends
(List the emerging trends from the meta-analysis)

# Contradictions & Disputed Findings
(Re-format the disputed blocks provided below clearly explaining the conflict. Keep citations!)

# Evidence Strength & Methodology
(Explain how the findings were derived using {len(graph.claim_nodes)} verified claims clustered algorithmically. Mention the overall confidence metric.)

# Research Gaps & Future Directions
(Combine the gaps and predictions)

# Sources
(Paste the EXACT citations block provided below)

=== DATA INJECTS ===

GOAL: {planner.research_goal}
{partial_warning}

[CONSENSUS FINDINGS BLOCK]
{consensus_text}

[EMERGING TRENDS BLOCK]
{trends_text}

[DISPUTED FINDINGS BLOCK]
{disputed_text}

[GAPS BLOCK]
{gaps_text}

[PREDICTIONS BLOCK]
{predictions_text}

[CITATIONS BLOCK]
{citation_text}
"""

    if len(prompt.split()) > settings.max_writer_words:
        prompt = " ".join(prompt.split()[:settings.max_writer_words])
        
    response = await llm.ainvoke([HumanMessage(content=prompt)])
    
    report = response.content.strip()
    
    # Final Phase 10 safety check: inject partial warning if LLM omitted it
    if analyst.is_partial and "⚠" not in report:
        report = partial_warning + report
        
    return report
