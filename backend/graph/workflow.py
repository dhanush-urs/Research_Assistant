"""
Production-grade fault-tolerant workflow for the multi-agent research pipeline.

Design principles:
- Every agent runs inside a guarded wrapper with a timeout and fallback.
- Failures are converted to warnings; the pipeline continues.
- No Python tracebacks are ever emitted to the user.
- Health state (completed/failed/retries) is tracked and emitted.
"""

import time
import json
import asyncio
import traceback
from datetime import datetime
from pathlib import Path
from typing import TypedDict, List, Dict, Any, Optional

from langgraph.graph import StateGraph, START, END

from models.schemas import (
    PlannerOutput, MapperOutput, SearchOutput, ExtractorOutput,
    AnalystOutput, SessionMetadata, FactCheckOutput, EvidenceOutput,
    ClaimVerificationOutput, IntentOutput, ClaimExtractionOutput,
    ClusteredEvidenceOutput, EvidenceGraphOutput, ConsensusOutput,
)

# ---------------------------------------------------------------------------
# Per-agent timeout budgets (seconds)
# ---------------------------------------------------------------------------
TIMEOUTS = {
    "planner":          15,
    "intent_resolver":  10,
    "mapper":           15,
    "search":           60,
    "extractor":       120,
    "fact_checker":    120,
    "claim_extractor": 120,
    "claim_verifier":  120,
    "evidence_graph":  180,
    "analyst":         180,
    "writer":          600,
}

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
class WorkflowHealth(TypedDict):
    completed: List[str]
    failed: List[str]
    warnings: List[str]
    retries: Dict[str, int]

class ResearchState(TypedDict):
    session_id: str
    query: str
    intent: dict
    planner: dict
    mapper: dict
    sources: dict
    extraction: dict
    fact_check: dict
    extracted_claims: dict
    claims: dict
    evidence: dict
    clustered_evidence: dict
    evidence_graph: dict
    consensus: dict
    analysis: dict
    session_metrics: dict
    report: str
    progress: List[str]
    logs: List[str]
    event_queue: asyncio.Queue
    health: WorkflowHealth

# ---------------------------------------------------------------------------
# Event & Health helpers
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.utcnow().isoformat()

def emit_event(state: ResearchState, agent: str, status: str, message: str,
               type_: str = "progress", **kwargs):
    event = {
        "type": type_,
        "agent": agent,
        "status": status,
        "message": message,
        "timestamp": _now(),
        **kwargs,
    }
    if type_ == "log":
        state["logs"].append(f"[{event['timestamp']}] {agent}: {message}")
    else:
        state["progress"].append(message)
    try:
        state["event_queue"].put_nowait(event)
    except Exception:
        pass


def _record_health(state: ResearchState, agent: str, outcome: str, retry_count: int = 0):
    h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}})
    if outcome == "complete":
        if agent not in h["completed"]:
            h["completed"].append(agent)
    elif outcome == "failed":
        if agent not in h["failed"]:
            h["failed"].append(agent)
    if retry_count:
        h["retries"][agent] = retry_count
    # Push a health-update event so the UI can reflect it live
    emit_event(state, "system", "health", json.dumps(h), type_="log")


# ---------------------------------------------------------------------------
# Friendly message builder — no tracebacks to users
# ---------------------------------------------------------------------------
def _friendly_error(agent: str, exc: Exception) -> str:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return f"{agent.capitalize().replace('_', ' ')} timed out. Using fallback strategy."
    if isinstance(exc, asyncio.CancelledError):
        return f"{agent.capitalize().replace('_', ' ')} was cancelled. Continuing with available data."
    name = type(exc).__name__
    short = str(exc)[:120]
    # Strip any path / traceback hints
    short = short.split("\n")[0]
    return f"{agent.capitalize().replace('_', ' ')} encountered {name}: {short}. Continuing."


# ---------------------------------------------------------------------------
# Guarded agent runner — the core fault-tolerance primitive
# ---------------------------------------------------------------------------
async def _run_agent(
    state: ResearchState,
    agent: str,
    coro,                        # awaitable returned by agent function
    fallback_result: Any,        # returned if coro fails
    on_success=None,             # optional callback(result) -> dict
    on_failure=None,             # optional callback() -> dict
    max_retries: int = 2,
) -> Any:
    """
    Run `coro` inside a timeout+retry envelope.
    - Catches TimeoutError, CancelledError, JSONDecodeError, and generic Exception.
    - Emits user-friendly status messages; never leaks tracebacks.
    - Returns `fallback_result` if all attempts fail.
    """
    timeout = TIMEOUTS.get(agent, 60)
    last_exc: Optional[Exception] = None
    retry_count = 0

    for attempt in range(1, max_retries + 2):   # +2: 1 base attempt + max_retries
        try:
            result = await asyncio.wait_for(coro if attempt == 1 else coro, timeout=timeout)
            _record_health(state, agent, "complete", retry_count)
            return result

        except (asyncio.TimeoutError, TimeoutError, asyncio.CancelledError,
                json.JSONDecodeError, Exception) as exc:
            last_exc = exc
            friendly = _friendly_error(agent, exc)

            if attempt <= max_retries:
                retry_count += 1
                delay = 1.5 ** attempt          # exponential: 1.5s, 2.25s, …
                emit_event(state, agent, "warning",
                           f"Attempt {attempt} failed – retrying in {delay:.1f}s. ({friendly})",
                           type_="log")
                _record_health(state, agent, "retry", retry_count)
                await asyncio.sleep(delay)
                # Recreate the coroutine on retry (callers must pass a factory)
                if callable(fallback_result) and hasattr(fallback_result, "__retry_coro__"):
                    coro = fallback_result.__retry_coro__()
                continue

            # All attempts exhausted
            h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}})
            h["warnings"].append(friendly)
            _record_health(state, agent, "failed", retry_count)
            emit_event(state, agent, "warning", friendly, type_="progress")
            emit_event(state, agent, "error", friendly, type_="log")
            return fallback_result

    return fallback_result


# ---------------------------------------------------------------------------
# Node helpers
# ---------------------------------------------------------------------------
def _save(run_dir: Path, filename: str, data: dict):
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        with open(run_dir / filename, "w") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

async def planner_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "planner", "log", "PLANNER_STARTED", type_="log")
    emit_event(state, "planner", "running", "Planning research strategy...")

    from agents.planner import run_planner

    fallback = PlannerOutput(
        research_goal=state["query"],
        tasks=[
            "Search for relevant sources",
            "Extract and categorise evidence",
            "Verify and cross-reference claims",
            "Generate comprehensive report",
        ],
    )

    async def _invoke():
        return await run_planner(state["query"])

    result = await _run_agent(
        state, "planner",
        _invoke(),
        fallback_result=fallback,
        max_retries=2,
    )

    planner_dict = result.model_dump() if hasattr(result, "model_dump") else fallback.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "planner.json", planner_dict)

    emit_event(state, "planner", "complete",
               f"Planned {len(planner_dict.get('tasks', []))} tasks",
               metrics={"duration": int(time.time() - t0)})
    return {"planner": planner_dict}


async def intent_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "intent_resolver", "running", "Resolving topic intent...")

    from agents.intent_resolver import run_intent_resolver

    fallback_intent = IntentOutput(
        user_query=state["query"],
        resolved_topic=state["query"],
        domain="general",
        aliases=[],
        scale="medium",
    )

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "intent_resolver", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        return await run_intent_resolver(state["query"], cb)

    result = await _run_agent(
        state, "intent_resolver",
        _invoke(),
        fallback_result=fallback_intent,
        max_retries=2,
    )

    intent_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_intent.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "intent.json", intent_dict)

    emit_event(state, "intent_resolver", "complete",
               f"Resolved to: {intent_dict.get('resolved_topic', state['query'])}",
               metrics={"duration": int(time.time() - t0)})
    return {"intent": intent_dict}


async def mapper_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "mapper", "log", "MAPPER_STARTED", type_="log")
    emit_event(state, "mapper", "running", "Mapping research subtopics...")

    from agents.research_mapper import run_mapper

    query = state.get("intent", {}).get("resolved_topic") or state["query"]
    fallback_mapper = MapperOutput(topic=query, subtopics=[query])

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "mapper", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        intent_out = IntentOutput(**state["intent"])
        return await run_mapper(intent_out, cb)

    result = await _run_agent(
        state, "mapper",
        _invoke(),
        fallback_result=fallback_mapper,
        max_retries=2,
    )

    mapper_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_mapper.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "mapper.json", mapper_dict)

    emit_event(state, "mapper", "complete",
               f"Generated {len(mapper_dict.get('subtopics', []))} subtopics",
               metrics={"duration": int(time.time() - t0)})
    return {"mapper": mapper_dict}


async def search_node(state: ResearchState) -> dict:
    emit_event(state, "search", "log", "SEARCH_STARTED", type_="log")
    emit_event(state, "search", "running", "Gathering sources...")

    from agents.search import run_search

    fallback_search = SearchOutput(sources=[], filtered_count=0, duration=0)

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "search", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        mapper_out = MapperOutput(**state["mapper"])
        planner_out = PlannerOutput(**state["planner"])
        return await run_search(mapper_out, planner_out, cb)

    result = await _run_agent(
        state, "search",
        _invoke(),
        fallback_result=fallback_search,
        max_retries=2,
    )

    sources_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_search.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "sources.json", sources_dict)

    n = len(sources_dict.get("sources", []))
    emit_event(state, "search", "complete", f"Found {n} sources",
               metrics={"sources_found": n, "duration": sources_dict.get("duration", 0)})
    return {"sources": sources_dict}


async def extractor_node(state: ResearchState) -> dict:
    emit_event(state, "extractor", "log", "EXTRACTOR_STARTED", type_="log")
    emit_event(state, "extractor", "running", "Starting extraction...")

    from agents.extractor import run_extractor

    fallback_ext = ExtractorOutput(documents=[], total_attempted=0, total_successful=0,
                                   total_words_extracted=0, duration=0)

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "extractor", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        search_out = SearchOutput(**state["sources"])
        return await run_extractor(search_out.sources, cb)

    result = await _run_agent(
        state, "extractor",
        _invoke(),
        fallback_result=fallback_ext,
        max_retries=1,
    )

    ext_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_ext.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "documents.json", ext_dict)

    words = ext_dict.get("total_words_extracted", 0)
    successful = ext_dict.get("total_successful", 0)

    if words < 500:
        msg = f"Low evidence warning: only {words} words extracted from {successful} sources. Continuing with available data."
        emit_event(state, "extractor", "warning", msg, type_="progress")
        h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}})
        h["warnings"].append(msg)
    else:
        emit_event(state, "extractor", "complete",
                   f"Extracted {words:,} words from {successful} sources",
                   metrics={"words_extracted": words, "duration": ext_dict.get("duration", 0)})

    return {"extraction": ext_dict}


async def fact_checker_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "fact_checker", "running", "Classifying and deduplicating sources...")

    from agents.fact_checker import run_fact_checker

    ext_dict = state.get("extraction", {})
    fallback_fc = FactCheckOutput(
        documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0
    )

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "fact_checker", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        ext_out = ExtractorOutput(**ext_dict)
        return await run_fact_checker(ext_out, cb)

    result = await _run_agent(
        state, "fact_checker",
        _invoke(),
        fallback_result=fallback_fc,
        max_retries=1,
    )

    fact_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_fc.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "fact_check_results.json", fact_dict)

    emit_event(state, "fact_checker", "complete",
               f"Avg quality: {int(fact_dict.get('average_quality_score', 0))}, "
               f"{fact_dict.get('duplicates_removed', 0)} duplicates removed",
               metrics={"duration": int(time.time() - t0)})
    return {"fact_check": fact_dict}


async def claim_extractor_node(state: ResearchState) -> dict:
    emit_event(state, "claim_extractor", "running", "Extracting claims...")

    from agents.claim_extractor import run_claim_extractor

    fallback_ce = ClaimExtractionOutput(claims=[], total_extracted=0, duration=0)

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "claim_extractor", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        fc_out = FactCheckOutput(**state["fact_check"])
        return await run_claim_extractor(fc_out, cb)

    result = await _run_agent(
        state, "claim_extractor",
        _invoke(),
        fallback_result=fallback_ce,
        max_retries=1,
    )

    claims_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_ce.model_dump()
    n = claims_dict.get("total_extracted", 0)

    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "extracted_claims.json", claims_dict)

    if n < 5:
        msg = f"Only {n} claims extracted. Evidence base is thin; report quality may be limited."
        emit_event(state, "claim_extractor", "warning", msg, type_="progress")
        h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}})
        h["warnings"].append(msg)
    else:
        emit_event(state, "claim_extractor", "complete",
                   f"Extracted {n} claims",
                   metrics={"claims_extracted": n, "duration": claims_dict.get("duration", 0)})

    return {"extracted_claims": claims_dict}


async def claim_verifier_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "claim_verifier", "running", "Verifying claims against sources...")

    from agents.claim_verifier import run_claim_verifier

    fallback_cv = ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0)

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "claim_verifier", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        fc_out = FactCheckOutput(**state["fact_check"])
        claims_out = ClaimExtractionOutput(**state["extracted_claims"])
        return await run_claim_verifier(fc_out, claims_out, cb)

    result = await _run_agent(
        state, "claim_verifier",
        _invoke(),
        fallback_result=fallback_cv,
        max_retries=1,
    )

    cv_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_cv.model_dump()
    n = len(cv_dict.get("verified_claims", []))

    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "verified_claims.json", cv_dict)

    emit_event(state, "claim_verifier", "complete",
               f"Verified {n} claims",
               metrics={"claims_verified": n, "duration": int(time.time() - t0)})
    return {"claims": cv_dict}


async def evidence_graph_builder_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "evidence_graph", "running", "Building evidence graph and topic clusters...")

    empty_graph = {
        "source_nodes": [], "claim_nodes": [], "entity_nodes": [],
        "topic_nodes": [], "edges": [],
    }

    try:
        from agents.evidence_graph import run_evidence_graph_builder
        claims_out = ClaimVerificationOutput(**state["claims"])
        fc_out = FactCheckOutput(**state["fact_check"])

        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "evidence_graph", status, msg, type_=ev_type, **kwargs)

        result = await asyncio.wait_for(
            run_evidence_graph_builder(claims_out, fc_out, cb),
            timeout=TIMEOUTS["evidence_graph"],
        )
        graph_dict = result.model_dump()

        run_dir = Path("data/research_runs") / state["session_id"]
        _save(run_dir, "evidence_graph.json", graph_dict)

        emit_event(state, "evidence_graph", "complete",
                   f"Graph built: {len(result.claim_nodes)} claims, "
                   f"{len(result.source_nodes)} sources, {len(result.topic_nodes)} topics",
                   metrics={"duration": int(time.time() - t0), "topics": len(result.topic_nodes)})
        _record_health(state, "evidence_graph", "complete")
        return {"evidence_graph": graph_dict}

    except Exception as exc:
        friendly = _friendly_error("evidence_graph", exc)
        emit_event(state, "evidence_graph", "warning",
                   f"Evidence Graph skipped: {friendly}", type_="progress")
        _record_health(state, "evidence_graph", "failed")
        return {"evidence_graph": empty_graph}


async def analyst_node(state: ResearchState) -> dict:
    emit_event(state, "analyst", "log", "ANALYST_STARTED", type_="log")
    emit_event(state, "analyst", "running", "Synthesising consensus and analysing findings...")

    empty_consensus = ConsensusOutput(
        consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0
    )
    empty_analysis = AnalystOutput(
        consensus_findings=[], conflicting_findings=[], emerging_trends=[],
        research_gaps=[], unique_insights=[], future_predictions=[],
        high_confidence_conclusions=[], average_confidence=0.0,
        is_partial=True, verification_coverage=0.0,
    )

    try:
        from agents.consensus_engine import run_consensus_engine
        from agents.analyst import run_analyst

        graph_out = EvidenceGraphOutput(**state.get("evidence_graph", {
            "source_nodes": [], "claim_nodes": [], "entity_nodes": [], "topic_nodes": [], "edges": []
        }))

        try:
            consensus_out = run_consensus_engine(graph_out)
        except Exception as ce:
            emit_event(state, "analyst", "warning",
                       f"Consensus engine warning: {str(ce)[:80]}. Proceeding with empty consensus.", type_="log")
            consensus_out = empty_consensus

        consensus_dict = consensus_out.model_dump()
        run_dir = Path("data/research_runs") / state["session_id"]
        _save(run_dir, "consensus.json", consensus_dict)

        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "analyst", status, msg, type_=ev_type, **kwargs)

        result = await asyncio.wait_for(
            run_analyst(graph_out, consensus_out, cb),
            timeout=TIMEOUTS["analyst"],
        )
        analysis_dict = result.model_dump()
        _save(run_dir, "analysis.json", analysis_dict)

        emit_event(state, "analyst", "complete", "Meta-analysis complete.")
        _record_health(state, "analyst", "complete")
        return {"consensus": consensus_dict, "analysis": analysis_dict}

    except Exception as exc:
        friendly = _friendly_error("analyst", exc)
        emit_event(state, "analyst", "warning", friendly, type_="progress")
        _record_health(state, "analyst", "failed")
        return {
            "consensus": empty_consensus.model_dump(),
            "analysis": empty_analysis.model_dump(),
        }


async def validation_gate_node(state: ResearchState) -> dict:
    emit_event(state, "system", "running", "Validating data integrity...")
    try:
        search_dict = state.get("sources", {})
        extraction_dict = state.get("extraction", {})
        claims_dict = state.get("extracted_claims", {})
        verified_claims_dict = state.get("claims", {})
        consensus_dict = state.get("consensus", {})

        sources_found = len(search_dict.get("sources", []))
        sources_used = extraction_dict.get("total_successful", 0)
        claims_extracted = claims_dict.get("total_extracted", 0)
        claims_verified = len(verified_claims_dict.get("verified_claims", []))
        findings_generated = consensus_dict.get("total_findings", 0)

        coverage = (claims_verified / claims_extracted * 100) if claims_extracted else 0.0

        metrics = state.get("session_metrics", {})
        metrics.update({
            "sources_found": sources_found,
            "sources_used": sources_used,
            "claims_extracted": claims_extracted,
            "claims_verified": claims_verified,
            "findings_generated": findings_generated,
            "verification_coverage": coverage,
        })

        emit_event(state, "system", "info",
                   f"Validation OK — {sources_used} sources, {claims_verified} claims, "
                   f"{coverage:.1f}% coverage", type_="log")
        return {"session_metrics": metrics}

    except Exception as exc:
        # Validation failures are non-fatal — log and continue
        emit_event(state, "system", "warning",
                   f"Validation warning: {str(exc)[:120]}. Proceeding to writer.", type_="log")
        return {"session_metrics": state.get("session_metrics", {})}


async def writer_node(state: ResearchState) -> dict:
    emit_event(state, "writer", "log", "WRITER_STARTED", type_="log")
    emit_event(state, "writer", "running", "Writing research report...")

    try:
        from agents.writer import run_writer

        planner_out = PlannerOutput(**state.get("planner", {
            "research_goal": state["query"], "tasks": []
        }))
        fc_out = FactCheckOutput(**state.get("fact_check", {
            "documents": [], "conflicts": [], "duplicates_removed": 0, "average_quality_score": 0
        }))

        raw_analysis = state.get("analysis", {})
        # Ensure required fields exist
        raw_analysis.setdefault("consensus_findings", [])
        raw_analysis.setdefault("conflicting_findings", [])
        raw_analysis.setdefault("emerging_trends", [])
        raw_analysis.setdefault("research_gaps", [])
        raw_analysis.setdefault("unique_insights", [])
        raw_analysis.setdefault("future_predictions", [])
        raw_analysis.setdefault("high_confidence_conclusions", [])
        raw_analysis.setdefault("average_confidence", 0.0)
        raw_analysis.setdefault("is_partial", True)
        raw_analysis.setdefault("verification_coverage", 0.0)
        analyst_out = AnalystOutput(**raw_analysis)

        raw_consensus = state.get("consensus", {})
        raw_consensus.setdefault("consensus_findings", [])
        raw_consensus.setdefault("emerging_findings", [])
        raw_consensus.setdefault("disputed_findings", [])
        raw_consensus.setdefault("total_findings", 0)
        consensus_out = ConsensusOutput(**raw_consensus)

        raw_graph = state.get("evidence_graph", {})
        raw_graph.setdefault("source_nodes", [])
        raw_graph.setdefault("claim_nodes", [])
        raw_graph.setdefault("entity_nodes", [])
        raw_graph.setdefault("topic_nodes", [])
        raw_graph.setdefault("edges", [])
        graph_out = EvidenceGraphOutput(**raw_graph)

        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "writer", status, msg, type_=ev_type, **kwargs)

        report = await asyncio.wait_for(
            run_writer(planner_out, fc_out, analyst_out, consensus_out, graph_out, cb),
            timeout=TIMEOUTS["writer"],
        )

        run_dir = Path("data/research_runs") / state["session_id"]
        _save(run_dir, "report.json", {"report": report})
        try:
            (run_dir / "report.md").write_text(report)
        except Exception:
            pass

        unique_domains = len({s.get("domain", "") for s in raw_graph["source_nodes"]})
        avg_confidence = (
            sum(f.confidence for f in consensus_out.consensus_findings)
            / max(1, len(consensus_out.consensus_findings))
        )

        ui_metrics = {
            "source_diversity": f"{unique_domains} distinct domains",
            "evidence_strength": f"{fc_out.average_quality_score:.1f}/100 avg quality",
            "consensus_strength": f"{avg_confidence:.1f}% avg confidence",
            "contradiction_count": len(consensus_out.disputed_findings),
        }

        emit_event(state, "writer", "log", "REPORT_COMPLETED", type_="log")
        emit_event(state, "writer", "complete", "Report generation complete")
        emit_event(state, "system", "complete", report, type_="report",
                   ui_metrics=ui_metrics,
                   analysis_stats=analyst_out.model_dump(),
                   evidence_stats=graph_out.model_dump(),
                   consensus_stats=consensus_out.model_dump())

        _record_health(state, "writer", "complete")
        return {"report": report}

    except Exception as exc:
        friendly = _friendly_error("writer", exc)
        emit_event(state, "writer", "warning", friendly, type_="progress")
        _record_health(state, "writer", "failed")
        # Return a minimal report instead of crashing
        minimal = (
            f"# Research Report: {state['query']}\n\n"
            f"> ⚠ Report generation encountered a problem: {friendly}\n\n"
            f"The pipeline collected data but the final synthesis could not be completed. "
            f"Please check the Findings and Sources tabs for available evidence."
        )
        emit_event(state, "system", "complete", minimal, type_="report",
                   ui_metrics={}, analysis_stats={}, evidence_stats={}, consensus_stats={})
        return {"report": minimal}


# ---------------------------------------------------------------------------
# Graph assembly
# ---------------------------------------------------------------------------
workflow = StateGraph(ResearchState)
workflow.add_node("planner_node",              planner_node)
workflow.add_node("intent_node",               intent_node)
workflow.add_node("mapper_node",               mapper_node)
workflow.add_node("search_node",               search_node)
workflow.add_node("extractor_node",            extractor_node)
workflow.add_node("fact_checker_node",         fact_checker_node)
workflow.add_node("claim_extractor_node",      claim_extractor_node)
workflow.add_node("claim_verifier_node",       claim_verifier_node)
workflow.add_node("evidence_graph_builder_node", evidence_graph_builder_node)
workflow.add_node("analyst_node",              analyst_node)
workflow.add_node("validation_gate_node",      validation_gate_node)
workflow.add_node("writer_node",               writer_node)

workflow.add_edge(START,                         "planner_node")
workflow.add_edge("planner_node",                "intent_node")
workflow.add_edge("intent_node",                 "mapper_node")
workflow.add_edge("mapper_node",                 "search_node")
workflow.add_edge("search_node",                 "extractor_node")
workflow.add_edge("extractor_node",              "fact_checker_node")
workflow.add_edge("fact_checker_node",           "claim_extractor_node")
workflow.add_edge("claim_extractor_node",        "claim_verifier_node")
workflow.add_edge("claim_verifier_node",         "evidence_graph_builder_node")
workflow.add_edge("evidence_graph_builder_node", "analyst_node")
workflow.add_edge("analyst_node",                "validation_gate_node")
workflow.add_edge("validation_gate_node",        "writer_node")
workflow.add_edge("writer_node",                 END)

app_graph = workflow.compile()
