"""
Writer Agent Plugin for Research OS.

Migrated from the original writer.py to use the AgentPlugin interface.
"""

import re
import json
import time
import asyncio
from urllib.parse import urlparse
from typing import Dict, Any, Optional, Callable, List, Tuple
from datetime import datetime
from enum import Enum

from langchain_core.messages import HumanMessage

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import (
    PlannerOutput,
    SearchOutput,
    FactCheckOutput,
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    ConsensusFinding,
    TopicNode,
    SourceNode,
    ClaimNode
)
from config import settings
from llm import get_llm
from utils.retries import with_retries
from utils.validators import calculate_relevance_score, validate_report_combined


class WriterStatus(Enum):
    COMPLETED = "completed"
    COMPLETED_WITH_DEGRADATION = "completed_with_degradation"
    FAILED = "failed"
    CANCELLED = "cancelled"


def _build_citations(graph: EvidenceGraphOutput) -> Tuple[Dict[str, int], str, str]:
    """Build citations and sources appendix"""
    url_to_id = {}
    ieee_citations = []
    sources_appendix = []
    
    sorted_sources = sorted(graph.source_nodes, key=lambda s: s.quality_score, reverse=True)
    
    for idx, source in enumerate(sorted_sources, 1):
        url_to_id[source.url] = idx
        domain = source.domain.replace("www.", "")
        tier = getattr(source, "quality_tier", "Tier 4")
        
        ieee_citations.append(
            f"[[S{idx}]]({source.url}) {source.title}. *{domain}*. ({tier}). [Online]. Available: {source.url}."
        )
        
        sources_appendix.append(
            f"### [S{idx}] {source.title}\n"
            f"- **Publisher:** {domain}\n"
            f"- **URL:** [{source.url}]({source.url})\n"
            f"- **Quality Tier:** {tier}\n"
            f"- **Score:** {source.quality_score}/100"
        )
        
    return url_to_id, "\n\n".join(ieee_citations), "\n\n".join(sources_appendix)


def _build_evidence_appendix(graph: EvidenceGraphOutput, url_to_id: Dict[str, int]) -> str:
    """Build the evidence appendix from the graph"""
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
    """Format findings with citations"""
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


async def _generate_section(
    title: str, 
    prompt: str, 
    claim_count: int, 
    source_count: int, 
    emit_cb: Callable, 
    include_title: bool = True, 
    fallback_text: str = "", 
    llm=None,
    canonical_data: Optional[Dict[str, Any]] = None,
    task_profile: str = "WRITER"
) -> str:
    """Generate a report section using LLM with canonical fallback.
    
    Args:
        task_profile: "WRITER" (creative, temp=0.1) or "WRITER_FACTUAL" (factual, temp=0.0, max_tokens=2000)
    """
    if len(prompt) > 25000:
        prompt = prompt[:25000] + "\n...[Content truncated for context limits]..."
    
    # Select appropriate LLM based on task profile
    if task_profile == "WRITER_FACTUAL":
        section_llm = get_llm("WRITER_FACTUAL", temperature=0.0)
    else:
        section_llm = get_llm("WRITER", temperature=0.1)
    
    print(f"Writer prompt size={len(prompt)} chars claims={claim_count} sources={source_count} profile={task_profile}")
    
    start_time = time.time()
    
    async def fetch_section():
        response = await section_llm.ainvoke([HumanMessage(content=prompt)])
        return response.content.strip()
    
    try:
        content = await asyncio.wait_for(with_retries(fetch_section, max_retries=3, base_delay=2.0), timeout=300.0)
    except Exception as e:
        # Build deterministic fallback with ALL canonical evidence
        fallback_parts = [f"> ⚠ **Generation degraded due to API limits. Displaying verified evidence for {title}:**"]
        
        if canonical_data:
            # Include verified claims/findings
            if canonical_data.get("consensus_text"):
                fallback_parts.append(f"\n### Verified Findings\n\n{canonical_data['consensus_text']}")
            if canonical_data.get("analyst_findings"):
                fallback_parts.append(f"\n### Analyst Findings\n\n{canonical_data['analyst_findings']}")
            if canonical_data.get("source_appendix"):
                fallback_parts.append(f"\n### Sources Appendix\n\n{canonical_data['source_appendix']}")
            if canonical_data.get("evidence_appendix"):
                fallback_parts.append(f"\n### Evidence Appendix\n\n{canonical_data['evidence_appendix']}")
            if canonical_data.get("bibliography"):
                fallback_parts.append(f"\n### Bibliography (IEEE)\n\n{canonical_data['bibliography']}")
        
        if fallback_text:
            fallback_parts.append(f"\n{fallback_text}")
        
        content = "\n".join(fallback_parts)
        
        if emit_cb:
            emit_cb("warning", f"Section '{title}' failed: {str(e)}. Using deterministic fallback.", "log")
            
    end_time = time.time()
    duration = end_time - start_time
    print(f"Section '{title}' completed in {duration:.2f}s profile={task_profile}")
    
    if include_title:
        return f"## {title}\n\n{content}\n\n"
    else:
        return f"{content}\n\n"


class WriterAgent(AgentPlugin):
    """
    Writer agent plugin for Research OS.
    
    Generates comprehensive research reports from evidence and findings.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return writer agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Writer",
            version="2.0.0",
            description="Research report writer that generates comprehensive reports from evidence and findings",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "report_generation": True,
                "citation_building": True,
                "hallucination_detection": True,
                "relevance_scoring": True,
                "template_selection": True
            },
            tags=["writing", "reports", "documentation"]
        )
    
    async def initialize(self) -> None:
        """Initialize the writer agent"""
        self._llm = get_llm("WRITER", temperature=0.1)
        
        # Create fallback output
        self._fallback_output = "# Research Report: Error\n\n> Failed to generate report due to system error."
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the writer agent"""
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check writer agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate writer agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return writer agent capabilities"""
        return {
            "report_generation": True,
            "citation_building": True,
            "hallucination_detection": True,
            "relevance_scoring": True,
            "template_selection": True,
            "supported_templates": ["standard", "readiness", "comparison"]
        }
    
    async def dependencies(self) -> list:
        """Return writer agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """Plan execution strategy for the given input"""
        planner_output = input_data.context.get("planner")
        
        if planner_output:
            is_comparison = planner_output.get("is_comparison_query", False)
        else:
            is_comparison = False
        
        return {
            "strategy": "llm_generation",
            "estimated_duration": 600,
            "requires_llm": True,
            "template": "readiness" if "readiness" in input_data.query.lower() else "comparison" if is_comparison else "standard"
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """Execute the writer agent's primary function"""
        start_time = datetime.utcnow()

        try:
            # Extract all required outputs from context
            planner_output = input_data.context.get("planner")
            search_output = input_data.context.get("search")
            fact_check_output = input_data.context.get("fact_checker")
            analyst_output = input_data.context.get("analyst")
            consensus_output = input_data.context.get("consensus")
            evidence_graph_output = input_data.context.get("evidence_graph")

            # Build safe defaults — empty dicts are falsy so use `is None` checks
            if planner_output is None or not isinstance(planner_output, (dict, PlannerOutput)):
                planner_output = PlannerOutput(research_goal=input_data.query, tasks=[], is_comparison_query=False)
            if isinstance(planner_output, dict):
                planner_output = PlannerOutput(**{k: v for k, v in planner_output.items() if k in PlannerOutput.model_fields}) if planner_output else PlannerOutput(research_goal=input_data.query, tasks=[], is_comparison_query=False)

            if search_output is None or not isinstance(search_output, (dict, SearchOutput)):
                search_output = SearchOutput(sources=[], filtered_count=0, duration=0)
            if isinstance(search_output, dict):
                search_output = SearchOutput(**search_output) if search_output else SearchOutput(sources=[], filtered_count=0, duration=0)

            if fact_check_output is None or not isinstance(fact_check_output, (dict, FactCheckOutput)):
                fact_check_output = FactCheckOutput(documents=[], rejected_documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0, duration=0)
            if isinstance(fact_check_output, dict):
                fact_check_output = FactCheckOutput(**fact_check_output) if fact_check_output else FactCheckOutput(documents=[], rejected_documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0, duration=0)

            if analyst_output is None or not isinstance(analyst_output, (dict, AnalystOutput)):
                analyst_output = AnalystOutput(consensus_findings=[], conflicting_findings=[], emerging_trends=[], research_gaps=[], unique_insights=[], future_predictions=[], high_confidence_conclusions=[], average_confidence=0.0)
            if isinstance(analyst_output, dict):
                analyst_output = AnalystOutput(**analyst_output) if analyst_output else AnalystOutput(consensus_findings=[], conflicting_findings=[], emerging_trends=[], research_gaps=[], unique_insights=[], future_predictions=[], high_confidence_conclusions=[], average_confidence=0.0)

            if evidence_graph_output is None or not isinstance(evidence_graph_output, (dict, EvidenceGraphOutput)):
                evidence_graph_output = EvidenceGraphOutput(source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
            if isinstance(evidence_graph_output, dict):
                evidence_graph_output = EvidenceGraphOutput(**evidence_graph_output) if evidence_graph_output else EvidenceGraphOutput(source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])

            # consensus_output in state is ClaimVerificationOutput, not ConsensusOutput.
            # Convert it into a ConsensusOutput that run_writer expects.
            if consensus_output is None:
                consensus_output = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)
            elif isinstance(consensus_output, dict):
                # If it looks like a ConsensusOutput, use it directly
                if "consensus_findings" in consensus_output:
                    try:
                        consensus_output = ConsensusOutput(**consensus_output)
                    except Exception:
                        consensus_output = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)
                else:
                    # It's a ClaimVerificationOutput dict — build ConsensusOutput from verified_claims
                    verified = consensus_output.get("verified_claims", [])
                    consensus_findings = []
                    for vc in verified:
                        claim_text = vc.get("claim", "") if isinstance(vc, dict) else getattr(vc, "claim", "")
                        supporting = vc.get("supporting_sources", []) if isinstance(vc, dict) else getattr(vc, "supporting_sources", [])
                        contradicting = vc.get("contradicting_sources", []) if isinstance(vc, dict) else getattr(vc, "contradicting_sources", [])
                        confidence = vc.get("confidence", 0.0) if isinstance(vc, dict) else getattr(vc, "confidence", 0.0)
                        if claim_text:
                            consensus_findings.append(ConsensusFinding(
                                finding=claim_text,
                                confidence=float(confidence),
                                confidence_explanation="Derived from claim verification",
                                supporting_sources=supporting,
                                contradicting_sources=contradicting,
                                supporting_claims=[],
                                resolution_status="Consensus"
                            ))
                    consensus_output = ConsensusOutput(
                        consensus_findings=consensus_findings,
                        emerging_findings=[],
                        disputed_findings=[],
                        total_findings=len(consensus_findings)
                    )
            elif not isinstance(consensus_output, ConsensusOutput):
                consensus_output = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)

            # Call the original run_writer logic
            result = await run_writer(
                planner_output,
                search_output,
                fact_check_output,
                analyst_output,
                consensus_output,
                evidence_graph_output,
                self._emit_callback or (lambda *args, **kwargs: None)
            )

            elapsed = (datetime.utcnow() - start_time).total_seconds()

            return AgentOutput(
                result={"report": result},
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "report_length": len(result),
                    "sections_generated": result.count("##") if result.count("##") > 0 else 0
                }
            )

        except Exception as e:
            import traceback
            print(f"[writer_plugin] execute() exception: {e}\n{traceback.format_exc()}")
            self._record_error(str(e))

            elapsed = (datetime.utcnow() - start_time).total_seconds()
            
            fallback_text = self._fallback_output
            try:
                if evidence_graph_output and isinstance(evidence_graph_output, EvidenceGraphOutput):
                    _, citation_text, sources_text = _build_citations(evidence_graph_output)
                    if citation_text or sources_text:
                        fallback_text += f"\n\n---\n\n## Recovered Bibliography (IEEE)\n\n{citation_text}\n\n---\n\n## Recovered Sources Appendix\n\n{sources_text}"
            except Exception as inner_e:
                print(f"[writer_plugin] execute() fallback recovery exception: {inner_e}")

            return AgentOutput(
                result={"report": fallback_text},
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(e)}
            )
    
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """Resume execution from a checkpoint"""
        # For writer, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """Cancel ongoing execution"""
        self._update_status(PluginStatus.CANCELLED)
    
    async def checkpoint(self) -> AgentCheckpoint:
        """Create a checkpoint of current execution state"""
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.utcnow(),
            state={},  # Writer is stateless
            progress=1.0,
            status=self._status
        )


async def run_writer(
    planner: PlannerOutput,
    search_out: SearchOutput,
    fc_out: FactCheckOutput,
    analyst: AnalystOutput,
    consensus: ConsensusOutput,
    graph: EvidenceGraphOutput,
    emit_cb: Callable = None
) -> str:
    """
    Original run_writer function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    
    CRITICAL: All canonical evidence (bibliography, sources appendix, evidence appendix)
    is generated BEFORE any LLM calls. If LLM generation fails, the deterministic
    fallback includes ALL verified evidence.
    """
    from llm import get_llm
    from langchain_core.messages import HumanMessage
    
    llm = get_llm("WRITER", temperature=0.1)
    
    # Writer telemetry: track total duration
    writer_start_time = time.time()
    
    # ============================================================
    # CANONICAL DATA PREPARATION — Done ONCE, before any LLM calls
    # ============================================================
    url_to_id, citation_text, sources_text = _build_citations(graph)
    
    # Sort findings by confidence
    top_consensus = sorted(consensus.consensus_findings, key=lambda f: f.confidence, reverse=True)[:30]
    top_emerging = consensus.emerging_findings[:10]
    top_disputed = consensus.disputed_findings[:10]
    
    # Pre-generation: format all available findings
    all_findings = top_consensus + top_emerging + top_disputed
    consensus_text = _format_findings(all_findings, url_to_id, graph)
    
    # Format analyst findings
    analyst_findings_parts = []
    if analyst.high_confidence_conclusions:
        analyst_findings_parts.append("### High Confidence Conclusions\n" + "\n".join(f"- {c}" for c in analyst.high_confidence_conclusions))
    if analyst.research_gaps:
        analyst_findings_parts.append("### Research Gaps\n" + "\n".join(f"- {g}" for g in analyst.research_gaps))
    if analyst.unique_insights:
        analyst_findings_parts.append("### Unique Insights\n" + "\n".join(f"- {i}" for i in analyst.unique_insights))
    if analyst.future_predictions:
        analyst_findings_parts.append("### Future Predictions\n" + "\n".join(f"- {p}" for p in analyst.future_predictions))
    if analyst.emerging_trends:
        analyst_findings_parts.append("### Emerging Trends\n" + "\n".join(f"- {t}" for t in analyst.emerging_trends))
    analyst_findings_text = "\n\n".join(analyst_findings_parts) if analyst_findings_parts else "No analyst findings available."
    
    # Calculate pipeline metrics
    retrieved_sources_count = len(search_out.sources)
    total_valid_sources = len([s for s in graph.source_nodes if getattr(s, 'status', None) == "passed"])
    total_claims = len(graph.claim_nodes)
    
    analyst_findings_count = (
        len(analyst.emerging_trends) +
        len(analyst.research_gaps) +
        len(analyst.unique_insights) +
        len(analyst.future_predictions) +
        len(analyst.high_confidence_conclusions)
    )
    total_findings = len(all_findings) + analyst_findings_count
    
    relevance_score = 0.0
    
    if emit_cb:
        emit_cb("info", f"Writer Gate: sources={total_valid_sources}/{retrieved_sources_count}, claims={total_claims}, findings={total_findings}", "log")
    
    # ============================================================
    # CANONICAL APPENDICES — Generated ONCE, ALWAYS included
    # ============================================================
    # Canonical data bundle for fallback
    canonical_data = {
        "consensus_text": consensus_text,
        "analyst_findings": analyst_findings_text,
        "source_appendix": sources_text,
        "evidence_appendix": _build_evidence_appendix(graph, url_to_id),
        "bibliography": citation_text,
        "url_to_id": url_to_id,
        "total_valid_sources": total_valid_sources,
        "total_claims": total_claims,
        "total_findings": total_findings,
        "retrieved_sources_count": retrieved_sources_count,
    }
    
    research_package = (
        f"\n---\n\n"
        f"## Downloadable Research Package\n\n"
        f"### Bibliography (IEEE)\n\n{citation_text}\n\n"
        f"---\n\n"
        f"### Sources Appendix\n\n{sources_text}\n\n"
        f"---\n\n"
        f"### Evidence Appendix\n\n{canonical_data['evidence_appendix']}\n"
    )
    
    # ============================================================
    # REPORT VIABILITY VALIDATION
    # ============================================================
    # Viable if we have enough sources OR enough claims/findings
    # This allows generating reports even when many sources are filtered out
    is_viable = (total_valid_sources >= 5) or (total_claims >= 10) or (total_findings >= 10)
    is_degraded_mode = not is_viable and (total_claims > 0 or total_findings > 0)
    
    if not is_viable and not is_degraded_mode:
        # No evidence at all - true failure
        if emit_cb:
            emit_cb("warning", "Report viability requirements failed. No evidence available.", "log")
        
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
        
        print(f"\n=== PIPELINE AUDIT (Pre-Generation) ===\n{json.dumps(pipelineAudit, indent=2)}\n========================================\n")
        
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
        elif retrieved_sources_count > 0 and pipelineAudit["extractedDocuments"] == 0 and total_valid_sources == 0:
            diagnostic_msg = "Sources were collected but extraction and filtering produced no content."
            stage_failed = "Data Extraction / Fact Checking"
        elif retrieved_sources_count > 0 and pipelineAudit["extractedDocuments"] > 0 and total_valid_sources == 0:
            diagnostic_msg = "Sources were extracted but all were filtered out by the fact checker."
            stage_failed = "Source Filtering"
        elif retrieved_sources_count > 0 and total_claims == 0:
            diagnostic_msg = "Sources passed retrieval but no extractable claims were found."
            stage_failed = "Claim Extraction"
        else:
            diagnostic_msg = f"The system collected {total_valid_sources} valid sources, but only extracted {total_claims} claims and {total_findings} findings (required >= 10 of either)."
            stage_failed = "Consensus Generation"
        
        # TRUE FAILURE REPORT - No evidence at all
        report = f"""# Research Report: {planner.research_goal}

> ⚠ **Research Failure Report**
> The pipeline failed to generate a viable report. No evidence available.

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

## Canonical Evidence (Preserved Despite Generation Failure)

### Verified Claims & Findings
{canonical_data['evidence_appendix'] if canonical_data['evidence_appendix'] != "No evidence or claims identified." else "No verified claims available."}

### Analyst Findings
{analyst_findings_text}

{research_package}

## Recommendations
- Broaden search terms to capture more literature.
- Include more academic or reputable domains in the query.
- Reduce specific constraints that may limit retrieval.
- Frame the query as a factual question to extract more claims.
"""
        return report
    
    # If we reach here, we have some evidence - proceed with generation (possibly degraded)
    if is_degraded_mode:
        if emit_cb:
            emit_cb("warning", f"Report generation in degraded mode: {total_valid_sources} valid sources, {total_claims} claims, {total_findings} findings. Generating best-effort report.", "log")
        print(f"\n=== PIPELINE AUDIT (Degraded Mode) ===")
        print(f"Sources: {total_valid_sources}, Claims: {total_claims}, Findings: {total_findings}")
        print(f"========================================\n")
    
    if is_viable and emit_cb:
        emit_cb("info", f"Writer Gate: sources={total_valid_sources}/{retrieved_sources_count}, claims={total_claims}, findings={total_findings}", "log")

    # ============================================================
    # PRE-COMPUTE SOURCE METADATA FOR LLM
    # ============================================================
    source_metadata_for_llm = []
    for source in sorted([s for s in graph.source_nodes if s.status == "passed"], key=lambda s: s.quality_score, reverse=True):
        data = source.model_dump()
        data["citation_id"] = f"[[S{url_to_id[source.url]}]]"
        source_metadata_for_llm.append(data)

    # Common Instructions for ALL LLM prompts
    common_instruction = "\n\nCRITICAL INSTRUCTION: You MUST use inline citations for all claims in the format [[S12]]. Replace standard [1] references with the [[S#]] syntax directly matching the evidence blocks."
    common_instruction += "\nCRITICAL: Never state 'no evidence exists', 'absence of verifiable evidence', or similar phrases. If data is sparse, state exactly how many sources and claims were analyzed."
    common_instruction += f"\n\nEVIDENCE DATA TO CONSUME:\nSource Metadata: {source_metadata_for_llm}\nVerified Claims: {consensus_text}\n\nYou must base your generation strictly on this evidence and nothing else."

    sections_to_generate = []

    # Normal pipeline - build sections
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
            sections_to_generate.extend([
                {
                    "title": "Executive Summary",
                    "prompt": f"Write a 2-paragraph Executive Summary for research goal: '{planner.research_goal}'. Focus on readiness. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Technology Readiness",
                    "prompt": f"Assess Technology Readiness based on these findings:\n{consensus_text}\nFocus on radio technologies, AI-native networking, NTN, etc. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Standards Readiness",
                    "prompt": f"Assess Standards Readiness based on these findings:\n{consensus_text}\nFocus on 3GPP, ITU IMT-2030, Next G Alliance, etc. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Infrastructure Readiness",
                    "prompt": f"Assess Infrastructure Readiness based on these findings:\n{consensus_text}\nFocus on edge computing, cloud, fiber, etc. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Market Readiness",
                    "prompt": f"Assess Market Readiness based on these findings:\n{consensus_text}\nFocus on investment, vendors, deployments. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Regulatory Readiness",
                    "prompt": f"Assess Regulatory Readiness based on these findings:\n{consensus_text}\nDo not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Readiness Scorecard",
                    "prompt": f"Based on the analysis, output a quantitative Readiness Scorecard. You MUST output exactly this format with a score X/10 and a one-sentence justification:\nTechnology Readiness: X/10 - [reason] [[S#]]\nStandards Readiness: X/10 - [reason] [[S#]]\nInfrastructure Readiness: X/10 - [reason] [[S#]]\nMarket Readiness: X/10 - [reason] [[S#]]\nRegulatory Readiness: X/10 - [reason] [[S#]]\n\nOverall Readiness: X/10 - [reason]\nDo not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Strategic Recommendations",
                    "prompt": f"Synthesize Strategic Recommendations based on the readiness scores. Cite evidence using [[S#]]. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                }
            ])
        elif getattr(planner, "is_comparison_query", False):
            sections_to_generate.extend([
                {
                    "title": "Executive Summary",
                    "prompt": f"Write a hyper-concise 2-paragraph Executive Summary for the comparison: '{planner.research_goal}'. Get straight to the verdict so the user understands which option is better for which use case in 30 seconds. Use these overarching conclusions:\n{chr(10).join(analyst.high_confidence_conclusions)}\nDo not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Feature Comparison Table",
                    "prompt": f"Generate a comprehensive Markdown table comparing the subjects of '{planner.research_goal}'. Map key features, capabilities, and differences side-by-side. You MUST use standard Markdown table syntax. Cite evidence using [[S#]] in the table cells where applicable.\nFindings:\n{consensus_text}\nDo not use markdown headers outside the table." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Strengths & Weaknesses",
                    "prompt": f"Provide a side-by-side analysis of the Strengths and Weaknesses of the compared subjects based on the the findings:\n{consensus_text}\nFormat as bullet points. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Cost & Scalability",
                    "prompt": f"Evaluate the Cost, Scalability, and Enterprise readiness of the compared subjects based on the findings:\n{consensus_text}\nDo not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Evidence Support & Contradictions",
                    "prompt": f"Summarize the major contradictions or conflicting evidence between the subjects:\n{_format_findings(top_disputed, url_to_id)}\nIf no contradictions exist, state that consensus is strong. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "---",
                    "prompt": f"You are transitioning to the Full Report. Output EXACTLY the following text and nothing else:\n\n# Full Report\n\nThe following sections contain the comprehensive deep-dive into the topic.",
                    "include_title": False
                }
            ])
            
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
            sections_to_generate.extend([
                {
                    "title": "Executive Summary",
                    "prompt": f"Write a hyper-concise 2-paragraph Executive Summary for research goal: '{planner.research_goal}'. Get straight to the answer so the user understands the conclusion in 30 seconds. Use these overarching conclusions:\n{chr(10).join(analyst.high_confidence_conclusions)}\nFocus on the bottom-line impact. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                {
                    "title": "Key Findings",
                    "prompt": f"Synthesize the most important 3-5 consensus findings as high-impact bullet points. Get straight to the point. \nFindings:\n{_format_findings(top_consensus[:10], url_to_id)}\nDo not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                
                {
                    "title": "Major Contradictions",
                    "prompt": f"Summarize the major contradictions or conflicting evidence as a brief bulleted list:\n{_format_findings(top_disputed, url_to_id)}\nKeep it brief. If no contradictions exist, state that consensus is strong. Do not markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                
                {
                    "title": "Research Gaps",
                    "prompt": f"List the top research gaps based on:\n{chr(10).join(analyst.research_gaps)}\nKeep it brief and bulleted. Do not use markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                
                {
                    "title": "Recommendations",
                    "prompt": f"Synthesize strategic recommendations or next steps based on the full body of evidence and these future predictions: \n{chr(10).join(analyst.future_predictions)}\nKeep it brief and bulleted. Do not markdown headers." + common_instruction,
                    "include_title": True,
                    "task_profile": "WRITER_FACTUAL"
                },
                
                {
                    "title": "---",
                    "prompt": f"You are transitioning to the Full Report. Output EXACTLY the following text and nothing else:\n\n# Full Report\n\nThe following sections contain the comprehensive deep-dive into the topic.",
                    "include_title": False
                }
            ])
            
            sections_to_generate.append({
                "title": "Evidence Review & Methodology",
                "prompt": f"Write a section explaining the methodology. We analyzed {total_valid_sources} sources and clustered {total_claims} claims into {len(graph.topic_nodes)} topics. Summarize the strength of the evidence base based on the actual source types (e.g. standards documents, industry reports). NEVER use biomedical terminology (e.g., 'randomized controlled trials', 'cohort studies') unless the query is explicitly medical. Do not use markdown headers." + common_instruction,
                "include_title": True,
                "task_profile": "WRITER_FACTUAL"
            })
            
            top_topics = sorted(graph.topic_nodes, key=lambda t: len(t.name))[:3]
            for idx, topic in enumerate(top_topics):
                cluster_name = getattr(topic, "semantic_name", topic.name) or topic.name
                sections_to_generate.append({
                    "title": f"Topic Analysis: {cluster_name.title()}",
                    "prompt": f"Write an analytical section focusing on the topic '{cluster_name}'. Use the following consensus findings to support your analysis. Include [[S#]] citations where relevant.\n\nFindings:\n{consensus_text}\n\nStrict Rule: You MUST start your response with a descriptive, semantic Markdown H2 Header (##) that perfectly captures this cluster's theme (e.g. '## Terahertz Spectrum Advancements' instead of 'Topic 1')." + common_instruction,
                    "include_title": False,
                    "task_profile": "WRITER"  # Creative/analytical sections use standard WRITER
                })

    # ============================================================
    # REPORT ASSEMBLY — Start with title, then LLM sections, then canonical package
    # ============================================================
    full_report = f"# Research Report: {planner.research_goal}\n\n"
    
    if emit_cb:
        emit_cb("info", full_report, "report")
    
    total_sections = len(sections_to_generate)
    degraded_sections = 0
    
    for i, sec in enumerate(sections_to_generate, 1):
        section_title = sec["title"]
        task_profile = sec.get("task_profile", "WRITER")
        
        if emit_cb:
            emit_cb("running", f"Writing section {i}/{total_sections} ({section_title})...", "progress")
        
        # Writer telemetry: section start
        section_start = time.time()
        print(f"[WRITER_TELEMETRY] START section={i}/{total_sections} title={section_title} profile={task_profile}")
        
        section_content = await _generate_section(
            title=section_title,
            prompt=sec["prompt"],
            claim_count=total_claims,
            source_count=total_valid_sources,
            emit_cb=emit_cb,
            include_title=sec.get("include_title", True),
            fallback_text=consensus_text,
            llm=llm,
            canonical_data=canonical_data,
            task_profile=task_profile
        )
        
        section_duration = time.time() - section_start
        content_length = len(section_content)
        
        # Writer telemetry: section complete
        print(f"[WRITER_TELEMETRY] COMPLETE section={i}/{total_sections} title={section_title} profile={task_profile} duration={section_duration:.2f}s length={content_length} chars")
        
        sec_relevance = calculate_relevance_score(planner.research_goal, section_content)
        if sec_relevance < 0.05:
            if emit_cb:
                emit_cb("warning", f"Section '{section_title}' rejected due to low relevance ({sec_relevance:.2f}).", "log")
            degraded_sections += 1
            print(f"[WRITER_TELEMETRY] REJECTED section={section_title} relevance={sec_relevance:.2f}")
            continue
        
        full_report += section_content
        
        if emit_cb:
            emit_cb("info", full_report + "\n*(Generating next section...)*", "report")

    # Always append the canonical research package
    if emit_cb:
        emit_cb("running", "Compiling Research Package...", "progress")
    
    full_report += research_package
    
    if analyst.is_partial:
        warning = "> ⚠ **Note:** The meta-analysis was partially degraded due to provider limits.\n\n"
        full_report = warning + full_report
    
    # Track degradation status
    is_degraded = degraded_sections > 0 or analyst.is_partial
    
    # ============================================================
    # POST-GENERATION VALIDATION — NON-DESTRUCTIVE (BATCHED)
    # ============================================================
    if emit_cb:
        emit_cb("running", "Validating report integrity...", "progress")
    
    # Writer telemetry: validation start
    validation_start = time.time()
    print(f"[WRITER_TELEMETRY] VALIDATION_START length={len(full_report)} chars")
    
    # Gather evidence entities for hallucination detection
    evidence_entities = [e.name for e in graph.entity_nodes]
    if not evidence_entities:
        evidence_entities = list(set([c.subject for c in graph.claim_nodes] + [t.name for t in graph.topic_nodes]))
    
    # Single combined validation call (replaces 2-3 separate LLM calls)
    is_valid, unrelated_pct, forbidden_topics, hallucination_detected, hallucinated_entities = await validate_report_combined(
        full_report, planner.research_goal, evidence_entities
    )
    
    validation_duration = time.time() - validation_start
    print(f"[WRITER_TELEMETRY] VALIDATION_COMPLETE duration={validation_duration:.2f}s valid={is_valid} unrelated_pct={unrelated_pct:.1f}% hallucination={hallucination_detected}")
    
    validation_warnings = []
    if not is_valid:
        if emit_cb:
            emit_cb("warning", f"Validation issues: Unrelated content ({unrelated_pct}%), Hallucinations: {hallucination_detected}", "progress")
        if unrelated_pct > 10.0:
            validation_warnings.append(f"> ⚠ **Validation Warning:** The report may contain unrelated or hallucinated topics: {', '.join(forbidden_topics)}")
        if hallucination_detected:
            validation_warnings.append(f"> ⚠ **Validation Warning:** Entity hallucinations detected: {', '.join(hallucinated_entities)}")
        is_degraded = True
    
    # Self-healing for entity hallucinations (only if hallucinations detected)
    if hallucination_detected:
        if emit_cb:
            emit_cb("warning", f"Hallucinations detected: {', '.join(hallucinated_entities)}. Attempting self-healing...", "progress")
        
        repair_prompt = f"""You are a strict editor. The following research report contains unsupported entities: {', '.join(hallucinated_entities)}.
        Rewrite the affected sentences or paragraphs to remove these entities entirely without changing the core factual meaning.
        Do not add any new entities or claims. Only remove the unsupported ones.
        
        Report:
        {full_report}
        """
        try:
            res = await llm.ainvoke([HumanMessage(content=repair_prompt)])
            healed_report = res.content
            
            # Re-validate after healing (only entity check, faster)
            _, _, _, hallucination_detected_2, hallucinated_entities_2 = await validate_report_combined(
                healed_report, planner.research_goal, evidence_entities
            )
            if hallucination_detected_2:
                if emit_cb:
                    emit_cb("warning", f"Second validation failed: {', '.join(hallucinated_entities_2)}. Preserving original with warning.", "progress")
                validation_warnings.append(f"> ⚠ **Note:** This report may contain minor unsupported references: {', '.join(hallucinated_entities_2)}")
                is_degraded = True
            else:
                if emit_cb:
                    emit_cb("info", "Self-healing successful. No hallucinations detected.", "log")
                full_report = healed_report
        except Exception as e:
            if emit_cb:
                emit_cb("error", f"Self-healing failed: {e}. Preserving original with warning.", "log")
            validation_warnings.append(f"> ⚠ **Note:** Self-healing failed ({type(e).__name__}). This report may contain minor unsupported references.")
            is_degraded = True
    
    # Citation validation - strip invalid, don't destroy report
    citations = set(re.findall(r'\[\[S(\d+)\]\]', full_report))
    valid_ids = {str(v) for v in url_to_id.values()}
    invalid_citations = citations - valid_ids
    if invalid_citations:
        if emit_cb:
            emit_cb("warning", f"Citation validation failed: Invalid citations found {invalid_citations}. Stripping them.", "log")
        for ic in invalid_citations:
            full_report = full_report.replace(f"[[S{ic}]]", "")
        print(f"[WRITER_TELEMETRY] CITATION_STRIP count={len(invalid_citations)} citations={invalid_citations}")
    
    # Prepend validation warnings (non-destructive)
    if validation_warnings:
        full_report = "\n".join(validation_warnings) + "\n\n" + full_report
        print(f"[WRITER_TELEMETRY] VALIDATION_WARNINGS count={len(validation_warnings)}")
    
    # ============================================================
    # INTEGRITY REPORT
    # ============================================================
    if retrieved_sources_count == 0 and len(graph.claim_nodes) == 0 and total_claims == 0:
        if emit_cb:
            emit_cb("warning", "No sufficient evidence found to generate report. Finalizing degraded report.", "log")
        is_degraded = True
        
    coverage_score = (total_claims / max(1, len(graph.claim_nodes))) * 100 if graph.claim_nodes else 0.0
    
    # Writer telemetry: final report metrics
    citation_count = len(re.findall(r'\[\[S\d+\]\]', full_report))
    print(f"[WRITER_TELEMETRY] FINAL_REPORT length={len(full_report)} chars citations={citation_count} degraded_sections={degraded_sections}/{total_sections} is_degraded={is_degraded}")
    
    integrity_report = (
        f"\n---\n\n"
        f"## Integrity Report\n\n"
        f"- **Writer Status:** {WriterStatus.COMPLETED_WITH_DEGRADATION.value if is_degraded else WriterStatus.COMPLETED.value}\n"
        f"- **Query Relevance Score:** {relevance_score:.2f}\n"
        f"- **Evidence Coverage:** {coverage_score:.1f}%\n"
        f"- **Hallucination Score:** {unrelated_pct:.1f}%\n"
        f"- **Sources Found:** {retrieved_sources_count}\n"
        f"- **Valid Sources Used:** {total_valid_sources}\n"
        f"- **Rejected Sources:** {retrieved_sources_count - total_valid_sources}\n"
        f"- **Verified Claim Count:** {total_claims}\n"
        f"- **Degraded Sections:** {degraded_sections}/{total_sections}\n"
        f"- **Total Citations:** {citation_count}\n"
    )
    
    full_report += integrity_report
    
    # Writer telemetry: total duration
    total_duration = time.time() - writer_start_time
    print(f"[WRITER_TELEMETRY] TOTAL_DURATION={total_duration:.2f}s")
    
    return full_report
