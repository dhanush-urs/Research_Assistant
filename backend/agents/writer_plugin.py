"""
Writer Agent Plugin for Research OS.

Fixes production defects:
- Centralized CitationEngine (IEEE, APA, BibTeX, DOI/authors/year/venue, deterministic IDs)
- Restricts body citation IDs strictly to accepted (status == "passed") sources
- Separates citation occurrences vs unique cited sources
- Stops duplicating full appendices into every failed section
- Tracks real degraded_sections count on LLM failure
- Fixes tautological coverage_score (now measures claims backed by graph edges / total claims)
- Stops dropping valid structural/synthesis sections (---, Research Gaps, Recommendations) via naive TF-IDF cutoff
- Protects bibliography & evidence appendices from LLM self-healing rewrites
- Optimizes token usage (compact evidence summary instead of raw dicts in every prompt)
- Uses bounded parallel section generation (Semaphore(2))
- Never labels unknown validation (-1.0%) as 0.0% hallucinations
"""

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

from langchain_core.messages import HumanMessage

from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from llm import get_llm
from models.schemas import (
    AnalystOutput,
    ConsensusFinding,
    ConsensusOutput,
    EvidenceGraphOutput,
    FactCheckOutput,
    PlannerOutput,
    SearchOutput,
)
from services.citation_engine import CitationEngine
from services.citation_entailment import (
    audit_and_repair_citations,
    build_accepted_docs_by_ref,
    build_claim_evidence_index,
    compute_uncovered_refs,
    format_traceable_evidence_appendix,
    retrieve_relevant_evidence,
)
from utils.validators import calculate_relevance_score, validate_report_combined

logger = logging.getLogger(__name__)


class WriterStatus(Enum):
    COMPLETED = "completed"
    COMPLETED_WITH_DEGRADATION = "completed_with_degradation"
    FAILED = "failed"
    CANCELLED = "cancelled"


def _build_citations(graph: EvidenceGraphOutput, passed_only: bool = True) -> Tuple[Dict[str, int], str, str]:
    """Build deterministic citations and sources appendix using CitationEngine."""
    engine = CitationEngine(graph.source_nodes, passed_only=passed_only)
    return engine.url_to_id, engine.format_ieee(), engine.format_sources_appendix()


def _build_evidence_appendix(
    graph: EvidenceGraphOutput,
    url_to_id: Dict[str, int],
    claim_records: Optional[List[Any]] = None,
    citation_engine: Optional[CitationEngine] = None,
) -> str:
    """Build claim-to-source traceable evidence appendix (with verbatim passages when available)."""
    if claim_records and citation_engine is not None:
        return format_traceable_evidence_appendix(claim_records, citation_engine)
    if not graph or not graph.claim_nodes:
        return "No verified claims were recorded in the evidence graph."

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
        sup_ids = sorted({url_to_id[u] for u in claim_supports.get(c.id, []) if u in url_to_id})
        con_ids = sorted({url_to_id[u] for u in claim_contradicts.get(c.id, []) if u in url_to_id})
        sup_str = " ".join(f"[[S{i}]]" for i in sup_ids) if sup_ids else "—"
        con_str = " ".join(f"[[S{i}]]" for i in con_ids) if con_ids else "—"
        status = getattr(c, "verification_status", "unverified")
        conf = getattr(c, "confidence", 0.0)
        blocks.append(
            f"**Claim:** {c.text}\n"
            f"**Verification Status:** {status} (Confidence: {conf:.0f}%)\n"
            f"**Supporting Evidence:** {sup_str}\n"
            f"**Opposing Evidence:** {con_str}"
        )
    return "\n\n".join(blocks)


def _format_findings(
    findings: List[ConsensusFinding],
    url_to_id: Dict[str, int],
    graph: Optional[EvidenceGraphOutput] = None,
) -> str:
    """Format consensus/disputed findings with canonical [[S#]] citations."""
    if not findings:
        if graph and graph.claim_nodes:
            return (
                "> ⚠ **Consensus synthesis produced no grouped findings meeting multi-source thresholds. "
                "Individual claims from accepted sources:**\n\n"
                + _build_evidence_appendix(graph, url_to_id)
            )
        return "No corroborated findings identified in this category."

    blocks = []
    for f in findings:
        sup_ids = sorted({url_to_id[u] for u in f.supporting_sources if u in url_to_id})
        con_ids = sorted({url_to_id[u] for u in f.contradicting_sources if u in url_to_id})
        sup_str = " ".join(f"[[S{i}]]" for i in sup_ids) if sup_ids else "—"
        con_str = " ".join(f"[[S{i}]]" for i in con_ids) if con_ids else "—"
        blocks.append(
            f"**Finding:** {f.finding}\n"
            f"**Status:** {f.resolution_status} | **Confidence:** {f.confidence}%\n"
            f"**Explanation:** {f.confidence_explanation}\n"
            f"**Supporting Evidence:** {sup_str}\n"
            f"**Opposing Evidence:** {con_str}"
        )
    return "\n\n".join(blocks)


def _format_finding_topics(findings: List[ConsensusFinding]) -> str:
    """Format high-level finding themes WITHOUT lumped cluster [[S#]] arrays (prevents tag bundling)."""
    if not findings:
        return "No grouped findings in this category."
    lines = []
    for f in findings:
        lines.append(f"- [{f.resolution_status}, conf {f.confidence:.0f}%] {f.finding}")
    return "\n".join(lines)


_CITATION_RULES = (
    "\n\nSTRICT CITATION & INTEGRITY RULES:\n"
    "1. Cite ONLY exact owning [[S#]] source(s) shown on each [C#] claim line — use the format [[S1]], [[S2]], etc.\n"
    "2. Write ONE factual claim per sentence (or place [[S#]] immediately after the exact clause/statistic it supports). "
    "NEVER bundle multiple unrelated [[S#]] tags at the end of a multi-fact sentence.\n"
    "3. Preserve exact numbers, units, and directions (e.g., slower vs faster, higher vs lower) from the supporting quote.\n"
    "4. Only use quotation marks for verbatim text copied from a supporting Quote field.\n"
    "5. Do NOT fabricate numbers, papers, URLs, entities, or citations. State uncertainty and contradictions honestly.\n"
    "6. Do NOT add extra markdown H1/H2 headers unless explicitly instructed.\n\n"
)


_INCOMPLETE_ENDING_WORDS = {
    "and", "or", "but", "the", "a", "an", "of", "in", "on", "to", "for", "with",
    "by", "from", "at", "as", "into", "between", "through", "across", "during",
    "including", "which", "that", "while", "where", "than", "such", "versus", "vs",
}


def _is_truncated_section(text: str) -> bool:
    """Detect mid-sentence cutoffs at the end of a generated Markdown section."""
    cleaned = (text or "").rstrip()
    if not cleaned:
        return True
    # Strip trailing citation brackets like [[S1]] [[S2]] before checking punctuation
    last_line = cleaned.splitlines()[-1].strip()
    if last_line.startswith("|") and last_line.endswith("|"):
        return False
    without_cites = re.sub(r"(?:\s*\[\[S\d+\]\])+$", "", last_line).rstrip()
    if not without_cites:
        return False
    if without_cites[-1] not in ".!?:)\"'`*]%":
        return True
    # Catch rare punctuation-less fragments inside trailing bold/quote markers
    stripped_alpha = re.sub(r"[\"'`*\)\]]+$", "", without_cites).rstrip()
    if stripped_alpha:
        last_word = re.findall(r"[A-Za-z]+", stripped_alpha)
        if last_word and last_word[-1].lower() in _INCOMPLETE_ENDING_WORDS and stripped_alpha[-1] not in ".!?":
            return True
    return False


def _merge_continuation(base: str, cont: str) -> str:
    """Append continuation text seamlessly without duplicating overlapping seam words."""
    b = (base or "").rstrip()
    c = (cont or "").strip()
    if not c:
        return b
    # Check suffix/prefix overlap up to 160 chars
    max_ov = min(len(b), len(c), 160)
    overlap = 0
    for n in range(max_ov, 15, -1):
        if b[-n:].lower() == c[:n].lower():
            overlap = n
            break
    if overlap > 0:
        return b + c[overlap:]
    sep = "" if (not b or b[-1] in "\n -—" or c[0] in ".,;:!?)]") else " "
    return f"{b}{sep}{c}"


def _strip_think_blocks(text: str) -> str:
    """Remove <think>...</think> reasoning blocks before emptiness checks or report output."""
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<think>.*$", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def _build_deterministic_section(
    title: str,
    claim_records: List[Any],
    *,
    research_goal: str = "",
    analyst: Optional[AnalystOutput] = None,
    citation_engine: Optional[CitationEngine] = None,
    retrieved_sources_count: int = 0,
    total_claims: int = 0,
    total_findings: int = 0,
    topic_count: int = 0,
    prefer_disputed: bool = False,
) -> str:
    """
    Build meaningful, evidence-grounded Markdown directly from verified [C#] claims
    and analyst outputs when LLM synthesis is exhausted or removal empties a section.
    Never invents facts, numbers, or citations.
    """
    t_low = (title or "").lower()
    total_valid = len(citation_engine.sources) if citation_engine else 0

    def _cite_str(rec: Any) -> str:
        refs = sorted(set(getattr(rec, "supporting_refs", []) or []) | set(getattr(rec, "contradicting_refs", []) or []))
        return " ".join(f"[[S{r}]]" for r in refs) if refs else ""

    selected = list(claim_records or [])
    if prefer_disputed:
        disputed = [r for r in selected if getattr(r, "verification_status", "") == "contradicted" or getattr(r, "contradicting_refs", [])]
        if disputed:
            selected = disputed

    if "methodology" in t_low:
        domains = sorted({(s.domain or "").replace("www.", "") for s in (citation_engine.sources if citation_engine else []) if s.domain})
        tier_counts: Dict[str, int] = {}
        for s in (citation_engine.sources if citation_engine else []):
            tier = getattr(s, "quality_tier", "Tier 4")
            tier_counts[tier] = tier_counts.get(tier, 0) + 1
        tier_summary = ", ".join(f"{k}: {v}" for k, v in sorted(tier_counts.items())) or "no tier breakdown"
        return (
            f"This report synthesized {total_valid} accepted sources (out of {retrieved_sources_count} retrieved), "
            f"extracting and linking {total_claims} claims across {topic_count} topic clusters into {total_findings} grouped findings. "
            f"Accepted source quality tiers comprise {tier_summary}, spanning {len(domains)} distinct domains."
        )

    if "gap" in t_low or "limitation" in t_low:
        lines: List[str] = []
        if analyst and analyst.research_gaps:
            lines.append("**Key Research Gaps Identified:**")
            lines.extend(f"- {g}" for g in analyst.research_gaps[:8])
        if analyst and analyst.future_predictions:
            lines.append("\n**Suggested Future Directions:**")
            lines.extend(f"- {p}" for p in analyst.future_predictions[:6])
        if not lines and selected:
            lines.append("**Evidence Coverage Limitations (Grounded Claims):**")
            for rec in selected[:6]:
                cites = _cite_str(rec)
                lines.append(f"- {rec.text} ({rec.verification_status}, {rec.confidence:.0f}%)" + (f" {cites}" if cites else ""))
        return "\n".join(lines) if lines else f"Evidence coverage is limited to {total_valid} accepted sources and {total_claims} verified claims."

    if "comparative" in t_low and selected:
        rows = [
            "| Claim / Dimension | Verified Evidence | Source(s) |",
            "|---|---|---|",
        ]
        for rec in selected[:8]:
            dim = (rec.topic_hint or "Evidence").replace("|", "/")[:45]
            txt = (rec.text or "").replace("|", "/").strip()
            cites = _cite_str(rec) or "—"
            rows.append(f"| {dim} | {txt} | {cites} |")
        return "\n".join(rows)

    if "conclusion" in t_low and analyst and analyst.high_confidence_conclusions:
        lines = [f"Based on {total_valid} accepted sources and {total_claims} verified claims addressing \"{research_goal}\":"]
        lines.extend(f"- {c}" for c in analyst.high_confidence_conclusions[:6])
        if selected:
            for rec in selected[:4]:
                cites = _cite_str(rec)
                if cites:
                    lines.append(f"- {rec.text} {cites}")
        return "\n".join(lines)

    if selected:
        bullets = []
        for rec in selected[:8]:
            cites = _cite_str(rec)
            quote = (getattr(rec, "exact_quote", "") or "").replace("\n", " ").strip()[:200]
            line = f"- {rec.text}" + (f" {cites}" if cites else "")
            if quote:
                line += f' — supporting excerpt: "{quote}"'
            bullets.append(line)
        intro = (
            f"Evidence addressing \"{research_goal}\" across {total_valid} accepted sources:"
            if "executive" in t_low
            else f"Key verified claims for {title} ({total_valid} accepted sources):"
        )
        return intro + "\n\n" + "\n".join(bullets)

    return ""


def _ensure_non_empty_sections(
    narrative_body: str,
    fallback_builders: Dict[str, Callable[[], str]],
) -> Tuple[str, List[str]]:
    """Backfill any required section emptied by removal of unsupported fabricated statements."""
    if not fallback_builders:
        return narrative_body, []
    parts = re.split(r"(?m)(?=^## )", narrative_body)
    out: List[str] = []
    backfilled: List[str] = []
    for part in parts:
        if not part.startswith("## "):
            out.append(part)
            continue
        first_nl = part.find("\n")
        header_line = part if first_nl == -1 else part[:first_nl]
        title = header_line[3:].strip()
        body = "" if first_nl == -1 else part[first_nl + 1:].strip()
        if not body and title in fallback_builders:
            fb = (fallback_builders[title]() or "").strip()
            if fb:
                out.append(f"{header_line}\n\n{fb}\n\n")
                backfilled.append(title)
                continue
        out.append(part)
    return "".join(out), backfilled


async def _generate_section(
    title: str,
    prompt: str,
    claim_count: int,
    source_count: int,
    emit_cb: Optional[Callable],
    include_title: bool = True,
    fallback_text: str = "",
    llm=None,
    canonical_data: Optional[Dict[str, Any]] = None,
    task_profile: str = "WRITER",
    citation_engine: Optional[CitationEngine] = None,
    max_continuations: int = 2,
    fallback_builder: Optional[Callable[[], str]] = None,
    alternate_profiles: Optional[List[str]] = None,
    max_empty_retries: int = 1,
) -> Tuple[str, bool]:
    """
    Generate a single report section with:
    - empty reasoning output detection (<think>-stripped) + bounded retry
    - alternate model-profile routing on empty/failed primary calls (production only)
    - finish_reason detection ('length' / 'max_tokens') & structural completeness check
    - targeted continuation (up to `max_continuations`) with overlap deduplication
    - inline citation validation on final output
    - evidence-grounded deterministic section fallback if all model profiles fail
    """
    if len(prompt) > 16000:
        prompt = prompt[:16000] + "\n...[Truncated to respect model context limits]..."

    primary_llm = llm if llm is not None else get_llm(task_profile, temperature=0.0 if task_profile == "WRITER_FACTUAL" else 0.15)
    # Build ordered (label, client) attempt list; never substitute alternate profiles when a mock `llm` is explicitly injected
    candidates: List[Tuple[str, Any]] = [(task_profile, primary_llm)]
    if llm is None:
        alt_list = alternate_profiles if alternate_profiles is not None else ["FAST_EXTRACTION"]
        for prof in alt_list:
            if prof and prof != task_profile:
                try:
                    candidates.append((prof, get_llm(prof, temperature=0.0)))
                except Exception:
                    continue

    did_degrade = False
    active_llm = primary_llm
    content = ""
    finish_reason = ""
    last_exc: Optional[Exception] = None

    for cand_idx, (prof_name, cand_llm) in enumerate(candidates):
        attempts_allowed = (1 + max(0, max_empty_retries)) if cand_idx == 0 else 1
        for attempt in range(attempts_allowed):
            try:
                response = await asyncio.wait_for(
                    cand_llm.ainvoke([HumanMessage(content=prompt)]),
                    timeout=150.0,
                )
                raw_content = getattr(response, "content", "") or ""
                content = _strip_think_blocks(raw_content)
                finish_reason = str(getattr(response, "finish_reason", "") or "").lower()
                if not content:
                    raise ValueError("Empty section output")
                active_llm = cand_llm
                if cand_idx > 0 and emit_cb:
                    emit_cb("info", f"Section '{title}' recovered via alternate profile {prof_name}.", "log")
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    f"Section '{title}' attempt {attempt + 1}/{attempts_allowed} on {prof_name} failed: {type(exc).__name__}"
                )
                if attempt + 1 < attempts_allowed:
                    await asyncio.sleep(0.5)
        if content:
            break

    if content:
        # Check finish_reason AND structural sentence completeness; run targeted continuation if truncated
        cont_count = 0
        while cont_count < max_continuations and (finish_reason in ("length", "max_tokens") or _is_truncated_section(content)):
            cont_count += 1
            tail = content[-500:]
            if emit_cb:
                emit_cb(
                    "info",
                    f"Section '{title}' truncated (finish_reason={finish_reason or 'incomplete_ending'}); requesting continuation {cont_count}/{max_continuations}.",
                    "log",
                )
            cont_prompt = (
                f"You were writing the '{title}' section of a research report and stopped mid-thought.\n"
                "Continue seamlessly from the exact end of the excerpt below. Do NOT repeat earlier text or start a new section heading. "
                "Cite ONLY valid [[S#]] IDs from the accepted source list, preserve exact numbers, and end with a complete sentence.\n\n"
                f"Trailing excerpt:\n\"\"\"{tail}\"\"\"\n\nContinuation:"
            )
            try:
                cont_res = await asyncio.wait_for(
                    active_llm.ainvoke([HumanMessage(content=cont_prompt)]),
                    timeout=90.0,
                )
                cont_text = _strip_think_blocks(getattr(cont_res, "content", "") or "")
                finish_reason = str(getattr(cont_res, "finish_reason", "") or "").lower()
                if not cont_text:
                    break
                content = _merge_continuation(content, cont_text)
            except asyncio.CancelledError:
                raise
            except Exception as cont_exc:
                logger.warning(f"Section '{title}' continuation {cont_count} failed: {type(cont_exc).__name__}")
                break

        # Validate & strip invalid citations on the final (possibly continued) section output
        if citation_engine is not None:
            content, _stripped = citation_engine.strip_invalid_citations(content)

        # Final section completeness check
        if finish_reason in ("length", "max_tokens") or _is_truncated_section(content):
            did_degrade = True
            if emit_cb:
                emit_cb("warning", f"Section '{title}' remained incomplete after {cont_count} continuation(s).", "log")
    else:
        did_degrade = True
        det_body = ""
        if fallback_builder is not None:
            try:
                det_body = (fallback_builder() or "").strip()
            except Exception:
                det_body = ""
        if det_body:
            content = det_body
            if emit_cb:
                emit_cb(
                    "warning",
                    f"Section '{title}' used deterministic evidence-grounded fallback after provider failure ({type(last_exc).__name__ if last_exc else 'EmptyOutput'}).",
                    "log",
                )
        else:
            snippet = (fallback_text or "").strip()[:800]
            content = (
                f"> ⚠ *Section '{title}' could not be synthesized due to provider limits "
                f"({type(last_exc).__name__ if last_exc else 'EmptyOutput'}). Refer to the Evidence Appendix and Bibliography below for complete verified evidence.*"
            )
            if snippet:
                content += f"\n\n{snippet}"
            if emit_cb:
                emit_cb("warning", f"Section '{title}' degraded ({type(last_exc).__name__ if last_exc else 'EmptyOutput'}).", "log")

    if include_title:
        return f"## {title}\n\n{content}\n\n", did_degrade
    return f"{content}\n\n", did_degrade


class WriterAgent(AgentPlugin):
    """Research report writer agent plugin."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Writer",
            version="2.1.0",
            description="Evidence-backed report writer with IEEE/APA/BibTeX citation integrity and non-destructive degradation",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "report_generation": True,
                "citation_building": True,
                "bibtex_export": True,
                "hallucination_detection": True,
                "template_selection": True,
            },
            tags=["writing", "reports", "citations"],
        )

    async def initialize(self) -> None:
        self._llm = get_llm("WRITER", temperature=0.1)
        self._fallback_output = "# Research Report: Error\n\n> Failed to generate report due to system error."
        self._update_status(PluginStatus.IDLE)

    async def shutdown(self) -> None:
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)

    async def health_check(self) -> Any:
        from core.plugin import PluginHealth
        self._update_uptime()
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.now(timezone.utc),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0,
        )

    async def validate(self) -> bool:
        return self._llm is not None

    async def capabilities(self) -> Dict[str, Any]:
        return {
            "report_generation": True,
            "citation_building": True,
            "hallucination_detection": True,
            "supported_templates": ["standard", "readiness", "comparison"],
        }

    async def dependencies(self) -> list:
        return []

    def set_emit_callback(self, callback: Callable) -> None:
        self._emit_callback = callback

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        planner_output = input_data.context.get("planner") or {}
        is_comp = planner_output.get("is_comparison_query", False) if isinstance(planner_output, dict) else False
        return {
            "strategy": "bounded_parallel_section_generation",
            "estimated_duration": 90,
            "requires_llm": True,
            "template": "readiness" if "readiness" in input_data.query.lower() else ("comparison" if is_comp else "standard"),
        }

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = datetime.now(timezone.utc)
        evidence_graph_output = None
        try:
            planner_raw = input_data.context.get("planner")
            search_raw = input_data.context.get("search")
            fc_raw = input_data.context.get("fact_checker")
            analyst_raw = input_data.context.get("analyst")
            consensus_raw = input_data.context.get("consensus")
            graph_raw = input_data.context.get("evidence_graph")

            if isinstance(planner_raw, PlannerOutput):
                planner_output = planner_raw
            elif isinstance(planner_raw, dict) and planner_raw:
                planner_output = PlannerOutput(**{k: v for k, v in planner_raw.items() if k in PlannerOutput.model_fields})
            else:
                planner_output = PlannerOutput(research_goal=input_data.query, tasks=[], is_comparison_query=False)

            if isinstance(search_raw, SearchOutput):
                search_output = search_raw
            elif isinstance(search_raw, dict) and search_raw:
                search_output = SearchOutput(**search_raw)
            else:
                search_output = SearchOutput(sources=[], filtered_count=0, duration=0)

            if isinstance(fc_raw, FactCheckOutput):
                fact_check_output = fc_raw
            elif isinstance(fc_raw, dict) and fc_raw:
                fact_check_output = FactCheckOutput(**fc_raw)
            else:
                fact_check_output = FactCheckOutput(documents=[], rejected_documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0, duration=0)

            if isinstance(analyst_raw, AnalystOutput):
                analyst_output = analyst_raw
            elif isinstance(analyst_raw, dict) and analyst_raw:
                analyst_output = AnalystOutput(**analyst_raw)
            else:
                analyst_output = AnalystOutput(
                    consensus_findings=[], conflicting_findings=[], emerging_trends=[],
                    research_gaps=[], unique_insights=[], future_predictions=[],
                    high_confidence_conclusions=[], average_confidence=0.0,
                )

            if isinstance(graph_raw, EvidenceGraphOutput):
                evidence_graph_output = graph_raw
            elif isinstance(graph_raw, dict) and graph_raw:
                evidence_graph_output = EvidenceGraphOutput(**graph_raw)
            else:
                evidence_graph_output = EvidenceGraphOutput(source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])

            if isinstance(consensus_raw, ConsensusOutput):
                consensus_output = consensus_raw
            elif isinstance(consensus_raw, dict) and "consensus_findings" in consensus_raw:
                consensus_output = ConsensusOutput(**consensus_raw)
            elif isinstance(consensus_raw, dict) and "verified_claims" in consensus_raw:
                cf = []
                for vc in consensus_raw.get("verified_claims", []):
                    claim_text = vc.get("claim", "") if isinstance(vc, dict) else getattr(vc, "claim", "")
                    if claim_text:
                        cf.append(ConsensusFinding(
                            finding=claim_text,
                            confidence=float(vc.get("confidence", 0.0) if isinstance(vc, dict) else getattr(vc, "confidence", 0.0)),
                            confidence_explanation="Derived from claim verification",
                            supporting_sources=vc.get("supporting_sources", []) if isinstance(vc, dict) else getattr(vc, "supporting_sources", []),
                            contradicting_sources=vc.get("contradicting_sources", []) if isinstance(vc, dict) else getattr(vc, "contradicting_sources", []),
                            supporting_claims=[claim_text],
                            resolution_status="Consensus",
                        ))
                consensus_output = ConsensusOutput(consensus_findings=cf, emerging_findings=[], disputed_findings=[], total_findings=len(cf))
            else:
                consensus_output = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)

            validation_meta = input_data.context.get("validation")
            claims_raw = input_data.context.get("claims")
            extracted_claims_raw = input_data.context.get("extracted_claims")
            report = await run_writer(
                planner_output,
                search_output,
                fact_check_output,
                analyst_output,
                consensus_output,
                evidence_graph_output,
                self._emit_callback or (lambda *args, **kwargs: None),
                validation_metrics=validation_meta,
                claims_out=claims_raw,
                extracted_claims_out=extracted_claims_raw,
            )

            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            return AgentOutput(
                result={"report": report},
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "report_length": len(report),
                    "sections_generated": report.count("## "),
                },
            )
        except Exception as exc:
            self._record_error(str(exc))
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            fallback_text = self._fallback_output
            try:
                if evidence_graph_output and isinstance(evidence_graph_output, EvidenceGraphOutput):
                    engine = CitationEngine(evidence_graph_output.source_nodes, passed_only=True)
                    ieee = engine.format_ieee()
                    src_app = engine.format_sources_appendix()
                    if ieee or src_app:
                        fallback_text += (
                            f"\n\n---\n\n## Recovered Bibliography (IEEE)\n\n{ieee}"
                            f"\n\n---\n\n## Recovered Sources Appendix\n\n{src_app}"
                        )
            except Exception:
                pass
            return AgentOutput(
                result={"report": fallback_text},
                status="error",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(exc)},
            )

    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {}),
        )
        return await self.execute(input_data)

    async def cancel(self) -> None:
        self._update_status(PluginStatus.CANCELLED)

    async def checkpoint(self) -> AgentCheckpoint:
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.now(timezone.utc),
            state={},
            progress=1.0,
            status=self._status,
        )


async def run_writer(
    planner: PlannerOutput,
    search_out: SearchOutput,
    fc_out: FactCheckOutput,
    analyst: AnalystOutput,
    consensus: ConsensusOutput,
    graph: EvidenceGraphOutput,
    emit_cb: Optional[Callable] = None,
    validation_metrics: Optional[Dict[str, Any]] = None,
    claims_out: Any = None,
    extracted_claims_out: Any = None,
) -> str:
    """Generate a structured, verifiable research report from canonical claim-level evidence."""
    writer_start_time = time.time()

    # Use ONLY accepted sources for citation numbering
    citation_engine = CitationEngine(graph.source_nodes, passed_only=True)
    url_to_id = citation_engine.url_to_id
    accepted_docs_by_ref = build_accepted_docs_by_ref(citation_engine, fc_out)
    claim_records = build_claim_evidence_index(
        graph,
        citation_engine,
        fc_out=fc_out,
        claims_out=claims_out,
        extracted_claims_out=extracted_claims_out,
        accepted_docs_by_ref=accepted_docs_by_ref,
    )
    ieee_citations = citation_engine.format_ieee()
    sources_appendix = citation_engine.format_sources_appendix()
    evidence_appendix = _build_evidence_appendix(
        graph, url_to_id, claim_records=claim_records, citation_engine=citation_engine
    )
    apa_citations = citation_engine.format_apa()

    top_consensus = sorted(consensus.consensus_findings, key=lambda f: f.confidence, reverse=True)[:20]
    top_emerging = consensus.emerging_findings[:10]
    top_disputed = consensus.disputed_findings[:10]
    all_findings = top_consensus + top_emerging + top_disputed
    consensus_text = _format_findings(all_findings, url_to_id, graph)

    analyst_parts = []
    if analyst.high_confidence_conclusions:
        analyst_parts.append("### High Confidence Conclusions\n" + "\n".join(f"- {c}" for c in analyst.high_confidence_conclusions))
    if analyst.research_gaps:
        analyst_parts.append("### Research Gaps\n" + "\n".join(f"- {g}" for g in analyst.research_gaps))
    if analyst.unique_insights:
        analyst_parts.append("### Unique Insights\n" + "\n".join(f"- {i}" for i in analyst.unique_insights))
    if analyst.future_predictions:
        analyst_parts.append("### Future Directions\n" + "\n".join(f"- {p}" for p in analyst.future_predictions))
    if analyst.emerging_trends:
        analyst_parts.append("### Emerging Trends\n" + "\n".join(f"- {t}" for t in analyst.emerging_trends))
    analyst_findings_text = "\n\n".join(analyst_parts) if analyst_parts else "No meta-analysis insights available."

    retrieved_sources_count = len(search_out.sources)
    total_valid_sources = len(citation_engine.sources)
    total_rejected_sources = len([d for d in fc_out.documents if getattr(d, "status", "") == "rejected"])
    total_claims = len(graph.claim_nodes)
    claims_with_edges = len({
        e.target_id for e in graph.edges if e.relationship in ("SUPPORTS", "CONTRADICTS")
    })
    total_findings = len(all_findings)

    # Real evidence coverage: fraction of graph claims linked to at least one accepted source edge
    coverage_score = (claims_with_edges / total_claims * 100.0) if total_claims > 0 else 0.0

    research_package = (
        f"\n---\n\n"
        f"## Downloadable Research Package\n\n"
        f"### Bibliography (IEEE)\n\n{ieee_citations or 'No accepted sources available.'}\n\n"
        f"---\n\n"
        f"### Bibliography (APA)\n\n{apa_citations or 'No accepted sources available.'}\n\n"
        f"---\n\n"
        f"### Sources Appendix\n\n{sources_appendix or 'No accepted sources available.'}\n\n"
        f"---\n\n"
        f"### Evidence Appendix\n\n{evidence_appendix}\n"
    )

    is_viable = (total_valid_sources >= 3) or (total_claims >= 5) or (total_findings >= 3)
    is_degraded_mode = (not is_viable) and (total_valid_sources > 0 or total_claims > 0 or total_findings > 0)

    if not is_viable and not is_degraded_mode:
        if retrieved_sources_count == 0:
            diagnostic_msg = "No sources were retrieved from search providers."
            stage_failed = "Source Collection"
        elif len(fc_out.documents) == 0:
            diagnostic_msg = "Sources were collected but extraction produced no documents."
            stage_failed = "Content Extraction"
        elif total_valid_sources == 0:
            diagnostic_msg = "Documents were extracted but all were rejected during fact checking."
            stage_failed = "Source Filtering"
        else:
            diagnostic_msg = "Sources passed filtering but no extractable claims were produced."
            stage_failed = "Claim Extraction"

        rejection_counts: Dict[str, int] = {}
        for d in fc_out.documents:
            if getattr(d, "status", "") == "rejected" and getattr(d, "reject_reason", None):
                r = d.reject_reason
                rejection_counts[r] = rejection_counts.get(r, 0) + 1
        rejection_bullets = "\n".join(f"- {cnt} sources rejected: {r}" for r, cnt in rejection_counts.items())

        return (
            f"# Research Report: {planner.research_goal}\n\n"
            f"> ⚠ **Research Failure Report**\n"
            f"> The pipeline could not produce an evidence-backed report.\n\n"
            f"## Pipeline Statistics\n"
            f"- **Sources Found:** {retrieved_sources_count}\n"
            f"- **Accepted Sources Used:** {total_valid_sources}\n"
            f"- **Rejected Sources:** {total_rejected_sources}\n"
            f"- **Verified Claims:** {total_claims}\n"
            f"- **Grouped Findings:** {total_findings}\n\n"
            f"## Failed Stage & Diagnostics\n"
            f"**Stage Failed:** {stage_failed}\n\n"
            f"{diagnostic_msg}\n\n"
            f"**Rejection Reasons:**\n"
            f"{rejection_bullets or '- No detailed rejection reasons recorded.'}\n\n"
            f"## Integrity Report\n"
            f"- **Writer Status:** {WriterStatus.FAILED.value}\n"
            f"- **Evidence Coverage:** 0.0%\n"
            f"- **Unique Cited Sources:** 0\n"
            f"- **Citation Occurrences:** 0\n"
            f"{research_package}"
        )

    verified_evidence_text = " ".join(c.text for c in graph.claim_nodes)
    relevance_score = calculate_relevance_score(planner.research_goal, verified_evidence_text or " ".join(s.title for s in citation_engine.sources))

    finding_themes_text = _format_finding_topics(all_findings)
    disputed_themes_text = _format_finding_topics(top_disputed)

    # Relevance-based claim-level evidence retrieval + token-aware batching across ALL accepted sources
    section_specs: List[Dict[str, Any]] = []
    if "readiness" in planner.research_goal.lower():
        section_specs = [
            {"title": "Executive Summary", "query": f"executive summary conclusion {planner.research_goal}", "lead": f"Write a concise 2-paragraph Executive Summary for: '{planner.research_goal}'. Cite each factual claim with its exact owning [[S#]].", "task_profile": "WRITER_FACTUAL"},
            {"title": "Technology & Standards Readiness", "query": f"technology standards architecture benchmarks {planner.research_goal}", "lead": "Assess technology and standards readiness strictly from the claim-level evidence below.", "task_profile": "WRITER_FACTUAL"},
            {"title": "Infrastructure, Market & Regulatory Readiness", "query": f"infrastructure market adoption regulation deployment cost {planner.research_goal}", "lead": "Assess infrastructure, market, and regulatory readiness strictly from the claim-level evidence below.", "task_profile": "WRITER_FACTUAL"},
            {"title": "Limitations & Recommendations", "query": f"limitations gaps risks trade-offs recommendations {planner.research_goal}", "lead": "Summarize key evidence limitations and actionable recommendations grounded strictly in the claims below.", "task_profile": "WRITER_FACTUAL"},
        ]
    elif getattr(planner, "is_comparison_query", False):
        section_specs = [
            {"title": "Executive Summary", "query": f"executive summary comparison verdict {planner.research_goal}", "lead": f"Write a concise 2-paragraph verdict for the comparison: '{planner.research_goal}'. Cite each factual claim separately with its exact [[S#]].", "task_profile": "WRITER_FACTUAL"},
            {"title": "Comparative Analysis", "query": f"comparison metrics latency cost accuracy throughput benchmarks {planner.research_goal}", "lead": f"Generate a clean 3-column Markdown comparison table (`| Dimension | Finding | Source(s) |`) and concise side-by-side analysis for '{planner.research_goal}'. Copy all numbers verbatim from [C#] claims below (never invent ranges) and cite the exact owning [[S#]] inside each row/clause.", "task_profile": "WRITER_FACTUAL"},
            {"title": "Supporting & Contradictory Evidence", "query": f"disputed contradicting conflicting mixed trade-offs limitations {planner.research_goal}", "lead": f"Summarize supporting consensus and contradictory/trade-off evidence.\nTheme overview (cite ONLY from [C#] claims below, never bundle unrelated tags):\n{disputed_themes_text}", "task_profile": "WRITER_FACTUAL", "prefer_disputed": True},
            {"title": "Research Gaps & Limitations", "query": f"research gaps limitations methodology uncertainty {planner.research_goal}", "lead": f"List research gaps and methodological limitations:\n{chr(10).join(analyst.research_gaps)}", "task_profile": "WRITER_FACTUAL"},
            {"title": "Conclusion & Recommendations", "query": f"recommendations conclusion decision criteria {planner.research_goal}", "lead": "Provide evidence-backed conclusions and recommendations for when to choose each option.", "task_profile": "WRITER"},
        ]
    else:
        section_specs = [
            {"title": "Executive Summary", "query": f"executive summary main findings statistics {planner.research_goal}", "lead": f"Write a concise 2-paragraph Executive Summary answering: '{planner.research_goal}'. Write one factual claim per sentence (or place [[S#]] right after each clause/statistic it supports).", "task_profile": "WRITER_FACTUAL"},
            {"title": "Research Methodology & Evidence Base", "query": f"methodology source quality peer reviewed academic studies benchmark {planner.research_goal}", "lead": f"Briefly explain that this report analyzed {total_valid_sources} accepted sources (out of {retrieved_sources_count} retrieved), extracted and linked {total_claims} claims across {len(graph.topic_nodes)} topic clusters, and produced {total_findings} grouped findings. Summarize the accepted source mix honestly.", "task_profile": "WRITER_FACTUAL"},
            {"title": "Detailed Findings", "query": f"detailed empirical findings quantitative metrics results {planner.research_goal}", "lead": f"Synthesize the primary findings in clear prose and concise bullets. Put the exact [[S#]] right after each claim/statistic.\nTheme overview (for structure only; cite from [C#] claims below):\n{finding_themes_text}", "task_profile": "WRITER_FACTUAL"},
            {"title": "Contradictory Evidence & Uncertainty", "query": f"contradictory disputed mixed negative slower worse limitations uncertainty {planner.research_goal}", "lead": f"Summarize disputed findings, trade-offs, or mixed evidence.\nDisputed theme overview:\n{disputed_themes_text}\nIf no contradictions were detected, state that honestly and note corpus size limitations.", "task_profile": "WRITER_FACTUAL", "prefer_disputed": True},
            {"title": "Research Gaps, Limitations & Future Directions", "query": f"research gaps limitations future work open questions {planner.research_goal}", "lead": f"Summarize research gaps, limitations, and future directions grounded in:\n{analyst_findings_text}", "task_profile": "WRITER"},
            {"title": "Conclusion", "query": f"conclusion summary synthesis overall verdict {planner.research_goal}", "lead": f"Write a concise, well-cited conclusion directly answering '{planner.research_goal}'.", "task_profile": "WRITER_FACTUAL"},
        ]

    # Build per-section token-aware evidence briefs and deterministic grounded fallback builders
    exposed_sources_union: set[int] = set()
    briefs_by_idx: List[Tuple[str, List[int], List[str]]] = []
    for spec in section_specs:
        brief, exp_src, exp_clm = retrieve_relevant_evidence(
            section_query=spec["query"],
            claim_records=claim_records,
            citation_engine=citation_engine,
            max_tokens=2300,
            prefer_disputed=bool(spec.get("prefer_disputed", False)),
        )
        exposed_sources_union.update(exp_src)
        briefs_by_idx.append((brief, exp_src, exp_clm))

    # Overflow batching: if large corpora exceed individual section budgets, inject uncovered accepted sources
    uncovered_refs = compute_uncovered_refs(total_valid_sources, exposed_sources_union)
    if uncovered_refs:
        target_idx = next((i for i, s in enumerate(section_specs) if "Methodology" in s["title"] or "Detailed Findings" in s["title"] or "Comparative" in s["title"]), 0)
        extra_brief, extra_src, extra_clm = retrieve_relevant_evidence(
            section_query=planner.research_goal,
            claim_records=claim_records,
            citation_engine=citation_engine,
            max_tokens=2000,
            ensure_refs=uncovered_refs,
        )
        exposed_sources_union.update(extra_src)
        briefs_by_idx[target_idx] = (extra_brief, extra_src, extra_clm)

    claims_by_ref = {rec.claim_ref: rec for rec in claim_records}
    fallback_builders: Dict[str, Callable[[], str]] = {}
    sections_to_generate: List[Dict[str, Any]] = []
    for spec, (brief, _exp_src, exp_clm) in zip(section_specs, briefs_by_idx):
        sec_claims = [claims_by_ref[cr] for cr in exp_clm if cr in claims_by_ref] or claim_records
        prefer_disp = bool(spec.get("prefer_disputed", False))

        def _make_fb(title=spec["title"], sc=sec_claims, pd=prefer_disp):
            return _build_deterministic_section(
                title,
                sc,
                research_goal=planner.research_goal,
                analyst=analyst,
                citation_engine=citation_engine,
                retrieved_sources_count=retrieved_sources_count,
                total_claims=total_claims,
                total_findings=total_findings,
                topic_count=len(graph.topic_nodes),
                prefer_disputed=pd,
            )

        fallback_builders[spec["title"]] = _make_fb
        sections_to_generate.append({
            "title": spec["title"],
            "prompt": f"{spec['lead']}{_CITATION_RULES}{brief}",
            "include_title": True,
            "task_profile": spec.get("task_profile", "WRITER"),
            "fallback_builder": _make_fb,
        })

    # Bounded parallel section generation (preserves deterministic order and respects rate limits)
    from config import settings
    sem = asyncio.Semaphore(max(1, int(getattr(settings, "writer_concurrency", 4))))
    total_sections = len(sections_to_generate)

    async def _run_section(idx: int, sec: Dict[str, Any]):
        async with sem:
            if emit_cb:
                emit_cb("running", f"Writing section {idx}/{total_sections} ({sec['title']})...", "progress")
            md, degraded = await _generate_section(
                title=sec["title"],
                prompt=sec["prompt"],
                claim_count=total_claims,
                source_count=total_valid_sources,
                emit_cb=emit_cb,
                include_title=sec.get("include_title", True),
                fallback_text=consensus_text[:600] if sec["title"] == "Detailed Findings" else "",
                task_profile=sec.get("task_profile", "WRITER"),
                citation_engine=citation_engine,
                fallback_builder=sec.get("fallback_builder"),
            )
            return idx, sec["title"], md, degraded

    section_results = await asyncio.gather(*(_run_section(i, s) for i, s in enumerate(sections_to_generate, 1)))
    section_results.sort(key=lambda x: x[0])

    narrative_body = f"# Research Report: {planner.research_goal}\n\n"
    if is_degraded_mode:
        narrative_body += (
            f"> ⚠ **Degraded Mode Report:** Only {total_valid_sources} accepted sources, "
            f"{total_claims} claims, and {total_findings} grouped findings were available. "
            f"Interpret conclusions cautiously.\n\n"
        )

    degraded_sections = 0
    for _idx, _title, md, did_degrade in section_results:
        if did_degrade:
            degraded_sections += 1
        narrative_body += md

    if analyst.is_partial:
        narrative_body = "> ⚠ **Note:** Meta-analysis was partially degraded due to provider limits or sparse clusters.\n\n" + narrative_body

    # Strip invalid [[S#]] citations from narrative body ONLY (never destroy report/appendices)
    narrative_body, stripped_ids = citation_engine.strip_invalid_citations(narrative_body)
    if stripped_ids and emit_cb:
        emit_cb("warning", f"Stripped invalid citation IDs: {stripped_ids}", "log")

    # Sentence- & claim-level citation entailment audit & removal BEFORE validation:
    # unsupported fabricated stats/quotes/statements are REMOVED from the main report and
    # preserved ONLY inside the Integrity Report audit log.
    narrative_body, entailment_stats = audit_and_repair_citations(
        narrative_body,
        citation_engine,
        claim_records,
        accepted_docs_by_ref=accepted_docs_by_ref,
        research_goal=planner.research_goal,
        exposed_source_refs=exposed_sources_union,
        remove_unsupported=True,
    )
    narrative_body, backfilled_sections = _ensure_non_empty_sections(narrative_body, fallback_builders)
    if backfilled_sections and emit_cb:
        emit_cb("info", f"Backfilled emptied section(s) from verified claims: {backfilled_sections}", "log")

    # Full untruncated evidence corpus for grounded entity lookup (removes arbitrary 80-entity cap!)
    corpus_parts: List[str] = [planner.research_goal or ""]
    corpus_parts.extend(e.name for e in graph.entity_nodes if e.name)
    corpus_parts.extend(t.name for t in graph.topic_nodes if t.name)
    for s in citation_engine.sources:
        corpus_parts.extend([s.title or "", s.domain or "", s.venue or ""])
        corpus_parts.extend(s.authors or [])
    corpus_parts.extend(c.text for c in graph.claim_nodes if c.text)
    for doc in fc_out.documents:
        if getattr(doc, "status", "") == "passed":
            corpus_parts.append(getattr(doc, "content", "") or "")
    evidence_corpus = "\n".join(p for p in corpus_parts if p)

    # Keep deduplicated entity summary for backwards-compatible signature
    evidence_entities = [e.name for e in graph.entity_nodes if e.name]
    if not evidence_entities and citation_engine.sources:
        evidence_entities = [s.title for s in citation_engine.sources if s.title]

    is_valid, unrelated_pct, forbidden_topics, hallucination_detected, hallucinated_entities = await validate_report_combined(
        narrative_body, planner.research_goal, evidence_entities, evidence_corpus=evidence_corpus
    )
    validation_unavailable = unrelated_pct < 0.0

    is_degraded = is_degraded_mode or degraded_sections > 0 or analyst.is_partial or validation_unavailable
    validation_warnings: List[str] = []
    if not is_valid:
        is_degraded = True
        if unrelated_pct > 10.0:
            validation_warnings.append(f"> ⚠ **Validation Warning:** Report may contain off-topic content ({unrelated_pct:.1f}%): {', '.join(forbidden_topics)}")
        if hallucination_detected:
            validation_warnings.append(f"> ⚠ **Validation Warning:** Potential unsupported entities detected: {', '.join(hallucinated_entities)}")
    if validation_unavailable:
        validation_warnings.append("> ℹ **Validation Note:** Automated LLM drift/hallucination validation was unavailable for this run.")

    if entailment_stats["citations_reattributed"] or entailment_stats["spurious_tags_pruned"]:
        if emit_cb:
            emit_cb(
                "info",
                f"Citation audit repaired {entailment_stats['citations_reattributed']} attribution(s) and pruned {entailment_stats['spurious_tags_pruned']} spurious tag(s).",
                "log",
            )
    if entailment_stats["unsupported_removed"] or entailment_stats["context_warnings"]:
        validation_warnings.append(
            f"> ℹ **Citation Audit Note:** {entailment_stats['unsupported_removed']} unsupported statement(s) removed from main report "
            f"(preserved in Integrity Report audit log), and {entailment_stats['context_warnings']} context/polarity caveat(s) noted."
        )

    citation_stats = citation_engine.validate_citations(narrative_body)

    if validation_warnings:
        narrative_body = "\n".join(validation_warnings) + "\n\n" + narrative_body

    hallucination_display = "Unavailable" if validation_unavailable else f"{unrelated_pct:.1f}%"
    structural_ok = "Pass" if total_valid_sources > 0 and citation_stats["is_valid"] else "Degraded"
    elapsed_total = round(time.time() - writer_start_time, 1)
    claims_with_quotes = sum(1 for r in claim_records if r.exact_quote)

    removed_audit_block = ""
    if entailment_stats.get("removed_unsupported"):
        audit_lines = []
        for item in entailment_stats["removed_unsupported"]:
            reasons = ", ".join(item.get("reasons", []))
            sec_name = item.get("section", "Report")
            txt = (item.get("text", "") or "").replace("\n", " ")
            audit_lines.append(f"- **[{sec_name} | {item.get('type', 'clause')} | {reasons}]** {txt}")
        removed_audit_block = (
            "\n### Removed Unsupported Claims / Statistics (Audit Log)\n\n"
            "These statements were removed from the published report body because they lacked backing in accepted sources:\n\n"
            + "\n".join(audit_lines)
            + "\n"
        )

    integrity_report = (
        f"\n---\n\n"
        f"## Integrity Report\n\n"
        f"- **Writer Status:** {WriterStatus.COMPLETED_WITH_DEGRADATION.value if is_degraded else WriterStatus.COMPLETED.value}\n"
        f"- **Structural Integrity:** {structural_ok}\n"
        f"- **Query Relevance Score (TF-IDF):** {relevance_score:.2f}\n"
        f"- **Evidence Coverage (linked claims):** {coverage_score:.1f}% ({claims_with_edges}/{total_claims})\n"
        f"- **Off-Topic / Hallucination Estimate:** {hallucination_display}\n"
        f"- **Sources Found:** {retrieved_sources_count}\n"
        f"- **Accepted Sources Used:** {total_valid_sources}\n"
        f"- **Accepted Sources Exposed to Writer:** {len(exposed_sources_union)}/{total_valid_sources}\n"
        f"- **Rejected Sources:** {total_rejected_sources}\n"
        f"- **Claims in Graph:** {total_claims} ({claims_with_quotes} with verbatim passages)\n"
        f"- **Grouped Findings:** {total_findings}\n"
        f"- **Degraded Sections:** {degraded_sections}/{total_sections}\n"
        f"- **Bibliography Entries:** {citation_stats['total_bibliography_entries']}\n"
        f"- **Unique Cited Sources (body):** {citation_stats['unique_cited_sources']}\n"
        f"- **Inline Citation Occurrences (body):** {citation_stats['citation_occurrences']}\n"
        f"- **Invalid Citations Stripped:** {len(stripped_ids)}\n"
        f"- **Citation Entailment Audit:** {entailment_stats['sentences_audited']} sentences audited; "
        f"{entailment_stats['numbers_verified']}/{entailment_stats['numbers_checked']} statistics verified "
        f"({entailment_stats['number_entailment_rate']:.1f}%); "
        f"{entailment_stats['quotes_verified']}/{entailment_stats['quotes_checked']} quotes verified; "
        f"{entailment_stats['spurious_tags_pruned']} spurious bundled tag(s) pruned; "
        f"{entailment_stats['citations_reattributed']} attribution(s) repaired; "
        f"{entailment_stats['unsupported_removed']} unsupported statement(s) removed from main report; "
        f"{entailment_stats['context_warnings']} context/polarity caveat(s)\n"
        f"- **Generation Time:** {elapsed_total}s\n"
        f"{removed_audit_block}"
    )

    return narrative_body + research_package + integrity_report
