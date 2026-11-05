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
import functools
import psutil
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
from db.database import init_db, async_session
from sqlalchemy import insert, update, select
from db.models import SourceModel, ClaimModel, EdgeModel
import json

# ---------------------------------------------------------------------------
# Per-agent timeout budgets (seconds)
# ---------------------------------------------------------------------------
TIMEOUTS = {
    "planner":          30,
    "intent_resolver":  20,
    "mapper":           30,
    "search":           120,
    "extractor":       600,
    "fact_checker":    300,
    "claim_extractor": 600,
    "claim_verifier":  600,
    "evidence_graph":  300,
    "analyst":         300,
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
    state["last_event_time"] = time.time()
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
    try:
        emit_event(state, "system", "health", json.dumps(h), type_="log")
    except Exception:
        # If health serialization fails, continue without crashing
        pass

def _trace_log(state: dict, node_name: str, phase: str = "after"):
    """Comprehensive state logging before/after each stage."""
    import json
    
    search_results = state.get("sources", {}).get("sources", [])
    extracted_sources = state.get("extraction", {}).get("documents", [])
    claims_list = state.get("extracted_claims", {}).get("claims", [])
    verified_claims = state.get("claims", {}).get("verified_claims", [])
    analysis = state.get("analysis", {}).get("consensus_findings", [])
    
    graph_sources = state.get("evidence_graph", {}).get("source_nodes", [])
    graph_claims = state.get("evidence_graph", {}).get("claim_nodes", [])
    
    valid_sources_fc = len([d for d in extracted_sources if getattr(d, 'status', None) == "passed"])
    valid_sources_graph = len([s for s in graph_sources if getattr(s, 'status', None) == "passed"])
    
    health = state.get("health", {})
    
    trace_data = {
        "session_id": state.get("session_id"),
        "stage": node_name,
        "phase": phase,
        "timestamp": _now(),
        "metrics": {
            "sources_found": len(search_results),
            "extracted_sources": len(extracted_sources),
            "filtered_sources": valid_sources_fc,
            "valid_sources_fc": valid_sources_fc,
            "valid_sources_graph": valid_sources_graph,
            "claims_extracted": len(claims_list),
            "verified_claims": len(verified_claims),
            "evidence_nodes": len(graph_claims),
            "evidence_edges": len(state.get("evidence_graph", {}).get("edges", [])),
            "findings": len(analysis),
        },
        "health": {
            "completed": health.get("completed", []),
            "failed": health.get("failed", []),
            "warnings": health.get("warnings", []),
            "errors_count": len(health.get("errors", [])),
        },
        "workflow_status": "running" if phase == "after" else "pending"
    }
    
    print(f"\n[TRACE] {phase.upper()} {node_name}")
    print(json.dumps(trace_data, indent=2))
    print("=" * 80 + "\n")
    
    # Also emit as log event for frontend
    emit_event(state, "system", "trace", json.dumps(trace_data), type_="log")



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
    coro_factory,                # Callable[[], Awaitable]
    fallback_result: Any,        # returned if coro fails
    on_success=None,             # optional callback(result) -> dict
    on_failure=None,             # optional callback() -> dict
    max_retries: int = 2,
) -> Any:
    """
    Run `coro_factory()` inside a timeout+retry envelope.
    - Catches TimeoutError, CancelledError, JSONDecodeError, and generic Exception.
    - Emits user-friendly status messages; never leaks tracebacks.
    - Returns `fallback_result` if all attempts fail.
    """
    timeout = TIMEOUTS.get(agent, 60)
    last_exc: Optional[Exception] = None
    retry_count = 0

    for attempt in range(1, max_retries + 2):   # +2: 1 base attempt + max_retries
        try:
            result = await asyncio.wait_for(coro_factory(), timeout=timeout)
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
                continue

            # All attempts exhausted
            import traceback
            tb = traceback.format_exc()
            h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []})
            if "errors" not in h:
                h["errors"] = []
            h["errors"].append({
                "stage": agent,
                "type": type(exc).__name__,
                "message": str(exc),
                "traceback": tb
            })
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
# Memory Monitoring & Safe Node Wrappers
# ---------------------------------------------------------------------------
def _check_memory(state: ResearchState, stage: str, point: str):
    try:
        mem = psutil.virtual_memory()
        pct = mem.percent
        emit_event(state, "system", "log", f"Memory at {stage} ({point}): {pct}%", type_="log")
        if pct > 85.0:
            emit_event(state, "system", "warning", f"High memory usage ({pct}%). Entering degraded mode.", type_="log")
            state.setdefault("health", {})["degraded_mode"] = True
    except Exception:
        pass

def safe_node(agent_name: str, fallback_key: str, fallback_factory):
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(state: ResearchState):
            state_mapping = {
                "planner": "PLANNING",
                "intent_resolver": "PLANNING",
                "mapper": "PLANNING",
                "search": "SEARCHING",
                "extractor": "EXTRACTING",
                "fact_checker": "FACT_CHECKING",
                "claim_extractor": "CLAIM_EXTRACTION",
                "claim_verifier": "CLAIM_VERIFICATION",
                "evidence_graph": "ANALYZING",
                "analyst": "ANALYZING",
                "validation_gate": "ANALYZING",
                "writer": "WRITING"
            }
            if agent_name in state_mapping:
                emit_event(state, "system", state_mapping[agent_name], f"Entering {state_mapping[agent_name]} state", type_="state")
                
            _check_memory(state, agent_name, "before")
            try:
                result = await func(state)
                _check_memory(state, agent_name, "after")
                return result
            except Exception as e:
                import traceback
                tb = traceback.format_exc()
                error_msg = f"{agent_name} crashed: {type(e).__name__}: {str(e)}"
                
                h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []})
                if "errors" not in h:
                    h["errors"] = []
                h["errors"].append({
                    "stage": agent_name,
                    "type": type(e).__name__,
                    "message": str(e),
                    "traceback": tb
                })
                
                _record_health(state, agent_name, "failed")
                emit_event(state, agent_name, "error", error_msg, type_="log")
                emit_event(state, agent_name, "warning", error_msg, type_="progress")
                
                fallback_val = fallback_factory(state) if callable(fallback_factory) else fallback_factory
                return {fallback_key: fallback_val}
        return wrapper
    return decorator

# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

@safe_node("planner", "planner", lambda s: PlannerOutput(research_goal=s.get("query", ""), tasks=[]).model_dump())
async def planner_node(state: ResearchState) -> dict:
    _trace_log(state, "planner", "before")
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
        _invoke,
        fallback_result=fallback,
        max_retries=2,
    )

    planner_dict = result.model_dump() if hasattr(result, "model_dump") else fallback.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "planner.json", planner_dict)

    emit_event(state, "planner", "complete",
               f"Planned {len(planner_dict.get('tasks', []))} tasks",
               metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "planner", "after")
    return {"planner": planner_dict}


@safe_node("intent_resolver", "intent", lambda s: IntentOutput(user_query=s.get("query",""), resolved_topic=s.get("query",""), domain="general", aliases=[], scale="medium").model_dump())
async def intent_node(state: ResearchState) -> dict:
    _trace_log(state, "intent_resolver", "before")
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
        _invoke,
        fallback_result=fallback_intent,
        max_retries=1,
    )

    intent_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_intent.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "intent.json", intent_dict)

    emit_event(state, "intent_resolver", "complete",
               f"Resolved to: {intent_dict.get('resolved_topic', state['query'])}",
               metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "intent_resolver", "after")
    return {"intent": intent_dict}


@safe_node("mapper", "mapper", lambda s: MapperOutput(topic=s.get("query",""), subtopics=[s.get("query","")]).model_dump())
async def mapper_node(state: ResearchState) -> dict:
    _trace_log(state, "mapper", "before")
    t0 = time.time()
    emit_event(state, "mapper", "log", "MAPPER_STARTED", type_="log")
    emit_event(state, "mapper", "running", "Mapping research subtopics...")

    from agents.research_mapper import run_mapper

    query = state.get("intent", {}).get("resolved_topic") or state["query"]
    fallback_mapper = MapperOutput(topic=query, subtopics=[query])
    fallback_mo = fallback_mapper

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "mapper", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        intent_out = IntentOutput(**state["intent"])
        return await run_mapper(intent_out, cb)

    result = await _run_agent(
        state, "mapper",
        _invoke,
        fallback_result=fallback_mo,
        max_retries=1,
    )

    mapper_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_mapper.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "mapper.json", mapper_dict)

    emit_event(state, "mapper", "complete",
               f"Generated {len(mapper_dict.get('subtopics', []))} subtopics",
               metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "mapper", "after")
    return {"mapper": mapper_dict}


@safe_node("search", "sources", lambda s: SearchOutput(sources=[], filtered_count=0, duration=0).model_dump())
async def search_node(state: ResearchState) -> dict:
    _trace_log(state, "search", "before")
    emit_event(state, "search", "log", "SEARCH_STARTED", type_="log")
    emit_event(state, "search", "running", "Gathering sources...")

    from agents.search import run_search

    fallback_search = SearchOutput(sources=[], filtered_count=0, duration=0)
    fallback_so = fallback_search

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "search", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        mapper_out = MapperOutput(**state["mapper"])
        planner_out = PlannerOutput(**state["planner"])
        return await run_search(mapper_out, planner_out, cb)

    result = await _run_agent(
        state, "search",
        _invoke,
        fallback_result=fallback_so,
        max_retries=1,
    )

    sources_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_search.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "sources.json", sources_dict)

    n = len(sources_dict.get("sources", []))
    emit_event(state, "search", "complete", f"Found {n} sources",
               metrics={"sources_found": n, "duration": sources_dict.get("duration", 0)})
    _trace_log(state, "search", "after")
    return {"sources": sources_dict}


@safe_node("extractor", "extraction", lambda s: ExtractorOutput(documents=[], total_attempted=0, total_successful=0, total_words_extracted=0, duration=0).model_dump())
async def extractor_node(state: ResearchState) -> dict:
    _trace_log(state, "extractor", "before")
    emit_event(state, "extractor", "log", "EXTRACTOR_STARTED", type_="log")
    emit_event(state, "extractor", "running", "Starting extraction...")

    from agents.extractor import run_extractor

    fallback_ext = ExtractorOutput(documents=[], total_attempted=0, total_successful=0,
                                   total_words_extracted=0, duration=0)
    fallback_ex = fallback_ext

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "extractor", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        search_out = SearchOutput(**state["sources"])
        return await run_extractor(search_out.sources, cb)

    result = await _run_agent(
        state, "extractor",
        _invoke,
        fallback_result=fallback_ex,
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

    _trace_log(state, "extractor", "after")
    return {"extraction": ext_dict}


@safe_node("fact_checker", "fact_check", lambda s: FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0).model_dump())
async def fact_checker_node(state: ResearchState) -> dict:
    _trace_log(state, "fact_checker", "before")
    t0 = time.time()
    emit_event(state, "fact_checker", "running", "Classifying and deduplicating sources...")

    from agents.fact_checker import run_fact_checker

    ext_dict = state.get("extraction", {})
    fallback_fc = FactCheckOutput(
        documents=ext_dict.get("documents", []), conflicts=[], duplicates_removed=0, average_quality_score=0.0
    )

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "fact_checker", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        ext_out = ExtractorOutput(**ext_dict)
        goal = state.get("planner", {}).get("research_goal", "")
        return await run_fact_checker(ext_out, goal, cb)

    result = await _run_agent(
        state, "fact_checker",
        _invoke,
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
               
    # Output Rejection Report
    rejected = fact_dict.get('rejected_documents', [])
    if rejected:
        report_lines = ["=== SOURCE REJECTION REPORT ==="]
        report_lines.append(f"{'Source':<50} | {'Quality Score':<13} | {'Reason Rejected'}")
        report_lines.append("-" * 100)
        for doc in rejected:
            url = doc.get("url", "")[:47] + "..." if len(doc.get("url", "")) > 50 else doc.get("url", "")
            q = doc.get("quality_score", 0)
            reason = doc.get("rejection_reason", "Unknown")
            report_lines.append(f"{url:<50} | {q:<13} | {reason}")
        report_lines.append("===================================")
        
        rejection_report_str = "\n".join(report_lines)
        emit_event(state, "fact_checker", "log", f"Rejection Report Generated:\n{rejection_report_str}", type_="log")
        _save(run_dir, "rejection_report.txt", rejection_report_str)

    _trace_log(state, "fact_checker", "after")
    return {"fact_check": fact_dict}


@safe_node("claim_extractor", "extracted_claims", lambda s: ClaimExtractionOutput(claims=[], total_extracted=0, duration=0).model_dump())
async def claim_extractor_node(state: ResearchState) -> dict:
    _trace_log(state, "claim_extractor", "before")
    emit_event(state, "claim_extractor", "running", "Extracting claims...")

    from agents.claim_extractor import run_claim_extractor

    fallback_ce = ClaimExtractionOutput(claims=[], total_extracted=0, duration=0)

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "claim_extractor", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        fc_out = FactCheckOutput(**state["fact_check"])
        
        # VERY IMPORTANT: Boundary logging
        total_fc_docs = len(fc_out.documents)
        passed_docs = [d for d in fc_out.documents if getattr(d, "status", "") == "passed"]
        rejected_docs = [d for d in fc_out.documents if getattr(d, "status", "") != "passed"]
        
        # Simulate what Claim Extractor will select
        valid_docs = sorted(passed_docs, key=lambda x: x.quality_score or 0, reverse=True)[:10]
        
        print("\n" + "="*50)
        print("BOUNDARY LOG: BEFORE run_claim_extractor")
        print(f"Total Fact Checker documents: {total_fc_docs}")
        print(f"Passed documents: {len(passed_docs)}")
        print(f"Rejected documents: {len(rejected_docs)}")
        print(f"Documents actually selected by Claim Extractor: {len(valid_docs)}")
        for i, d in enumerate(valid_docs):
            print(f"  Selected Doc {i}: status={getattr(d, 'status', 'None')}, quality={getattr(d, 'quality_score', 'None')}, url={d.url[:50]}")
        print("="*50 + "\n")
        
        result = await run_claim_extractor(fc_out, cb)
        print(f"\nBOUNDARY LOG: AFTER run_claim_extractor -> Extracted claim count: {result.total_extracted}\n")
        return result

    result = await _run_agent(
        state, "claim_extractor",
        _invoke,
        fallback_result=fallback_ce,
        max_retries=1,
    )

    claims_dict = result.model_dump() if hasattr(result, "model_dump") else fallback_ce.model_dump()
    n = claims_dict.get("total_extracted", 0)
    print(f"[DEBUG claim_extractor] result: total_extracted={n}")

    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "extracted_claims.json", claims_dict)
    
    debugger_logs = claims_dict.get("debugger_logs", [])
    if debugger_logs:
        _save(run_dir, "claim_extraction_debugger.json", debugger_logs)
        
        # Calculate summary metrics to emit
        total_gen = sum(log.get("Claims Generated", 0) for log in debugger_logs)
        total_rej = sum(log.get("Claims Rejected", 0) for log in debugger_logs)
        emit_event(state, "claim_extractor", "log", f"Debugger summary: {total_gen} generated, {total_rej} rejected", type_="log")
        
        # Output Extraction Rejection Report
        report_lines = ["=== EXTRACTION REJECTION REPORT ==="]
        report_lines.append(f"{'Source':<50} | {'Quality Score':<13} | {'Claims Rejected':<15} | {'Reason Rejected'}")
        report_lines.append("-" * 120)
        has_rejections = False
        for log in debugger_logs:
            if log.get("Reason") or log.get("Claims Rejected", 0) > 0:
                has_rejections = True
                url = log.get("Source", "")[:47] + "..." if len(log.get("Source", "")) > 50 else log.get("Source", "")
                q = log.get("Quality Score", "N/A")
                rej_count = log.get("Claims Rejected", 0)
                reason = log.get("Reason", "Unknown")
                report_lines.append(f"{url:<50} | {str(q):<13} | {str(rej_count):<15} | {reason}")
        report_lines.append("=======================================")
        
        if has_rejections:
            ext_rejection_report_str = "\n".join(report_lines)
            emit_event(state, "claim_extractor", "log", f"Extraction Rejections:\n{ext_rejection_report_str}", type_="log")
            _save(run_dir, "extraction_rejection_report.txt", ext_rejection_report_str)

    if n < 5:
        msg = f"Only {n} claims extracted. Evidence base is thin; report quality may be limited."
        emit_event(state, "claim_extractor", "warning", msg, type_="progress")
        h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}})
        h["warnings"].append(msg)
        
        extracted_words = state.get("extraction", {}).get("total_words_extracted", 0)
        fc_docs_len = len(state.get("fact_check", {}).get("documents", []))
        if extracted_words > 10000 and fc_docs_len > 0 and n == 0:
            emit_event(state, "claim_extractor", "warning", "Claim extraction returned 0 claims despite a non-empty corpus. Continuing to verification in degraded mode.", type_="log")
            
    else:
        emit_event(state, "claim_extractor", "complete",
                   f"Extracted {n} claims",
                   metrics={"claims_extracted": n, "duration": claims_dict.get("duration", 0)})

    _trace_log(state, "claim_extractor", "after")
    return {"extracted_claims": claims_dict}


@safe_node("claim_verifier", "claims", lambda s: ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0, duration=0).model_dump())
async def claim_verifier_node(state: ResearchState) -> dict:
    _trace_log(state, "claim_verifier", "before")
    t0 = time.time()
    emit_event(state, "claim_verifier", "running", "Verifying claims against sources...")

    from agents.claim_verifier import run_claim_verifier

    claims_dict = state.get("extracted_claims", {})
    fallback_claims = []
    for c in claims_dict.get("claims", []):
        claim_text = c.get("atomic_statement", "") if isinstance(c, dict) else getattr(c, "atomic_statement", "")
        fallback_claims.append({
            "claim": claim_text,
            "supporting_sources": [],
            "contradicting_sources": [],
            "support_count": 0,
            "contradiction_count": 0,
            "confidence": 0.0
        })
    fallback_cv = ClaimVerificationOutput(verified_claims=fallback_claims, conflicts=[], total_rejected=0, duration=0)

    def cb(status, msg, ev_type="progress", **kwargs):
        emit_event(state, "claim_verifier", status, msg, type_=ev_type, **kwargs)

    async def _invoke():
        fc_out = FactCheckOutput(**state["fact_check"])
        claims_out = ClaimExtractionOutput(**state["extracted_claims"])
        return await run_claim_verifier(fc_out, claims_out, cb)

    result = await _run_agent(
        state, "claim_verifier",
        _invoke,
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
    _trace_log(state, "claim_verifier", "after")
    return {"claims": cv_dict}


@safe_node("evidence_graph", "evidence_graph", lambda s: {"source_nodes": [], "claim_nodes": [], "entity_nodes": [], "topic_nodes": [], "edges": []})
async def evidence_graph_builder_node(state: ResearchState) -> dict:
    _trace_log(state, "evidence_graph", "before")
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
        
        # Persist graph to SQLite database with proper UPSERT
        try:
            await init_db()
            async with async_session() as db:
                from db.models import SourceModel, ClaimModel, EdgeModel
                from sqlalchemy.dialects.sqlite import insert as sqlite_insert
                
                # Batch UPSERT for sources using SQLite INSERT ... ON CONFLICT
                for src in result.source_nodes:
                    stmt = sqlite_insert(SourceModel).values(
                        id=src.id,
                        url=src.url,
                        domain=src.domain,
                        title=src.title,
                        source_type=src.source_type,
                        quality_score=src.quality_score,
                        credibility_score=getattr(src, "credibility_score", 0.0)
                    )
                    # Update on conflict for URL (unique constraint)
                    stmt = stmt.on_conflict_do_update(
                        index_elements=['url'],
                        set_=dict(
                            id=src.id,
                            domain=src.domain,
                            title=src.title,
                            source_type=src.source_type,
                            quality_score=src.quality_score,
                            credibility_score=getattr(src, "credibility_score", 0.0)
                        )
                    )
                    await db.execute(stmt)
                
                # Batch UPSERT for claims using SQLite INSERT ... ON CONFLICT
                for claim in result.claim_nodes:
                    stmt = sqlite_insert(ClaimModel).values(
                        id=claim.id,
                        source_id=getattr(claim, "source_id", None),
                        atomic_statement=getattr(claim, "text", ""),
                        exact_quote=getattr(claim, "exact_quote", ""),
                        subject=getattr(claim, "subject", "")
                    )
                    # Update on conflict for primary key
                    stmt = stmt.on_conflict_do_update(
                        index_elements=['id'],
                        set_=dict(
                            source_id=getattr(claim, "source_id", None),
                            atomic_statement=getattr(claim, "text", ""),
                            exact_quote=getattr(claim, "exact_quote", ""),
                            subject=getattr(claim, "subject", "")
                        )
                    )
                    await db.execute(stmt)
                
                for edge in result.edges:
                    edge_id = f"{edge.source_id}_{edge.target_id}_{edge.relationship}"
                    stmt = sqlite_insert(EdgeModel).values(
                        id=edge_id,
                        source_id=edge.source_id,
                        target_id=edge.target_id,
                        relationship_type=edge.relationship,
                        confidence=edge.weight
                    )
                    stmt = stmt.on_conflict_do_update(
                        index_elements=['id'],
                        set_=dict(
                            source_id=edge.source_id,
                            target_id=edge.target_id,
                            relationship_type=edge.relationship,
                            confidence=edge.weight
                        )
                    )
                    await db.execute(stmt)
                
                await db.commit()
            cb("log", "Evidence Graph persisted to SQLite DB successfully.", "log")
        except Exception as e:
            cb("error", f"Failed to persist graph to DB: {e}", "log")
            
        # --- INTEGRITY CHECK ---
        source_count = len(fc_out.documents)
        graph_sources = len(result.source_nodes)
        
        if source_count > 0 and graph_sources == 0:
            raise ValueError("PIPELINE ERROR: Sources dropped during graph construction. Expected sources to appear in graph nodes even if no claims exist.")

        emit_event(state, "evidence_graph", "complete",
                   f"Graph built: {len(result.claim_nodes)} claims, "
                   f"{len(result.source_nodes)} sources, {len(result.topic_nodes)} topics",
                   metrics={"duration": int(time.time() - t0), "topics": len(result.topic_nodes)})
        _record_health(state, "evidence_graph", "complete")
        _trace_log(state, "evidence_graph", "after")
        return {"evidence_graph": graph_dict}

    except Exception as exc:
        print(f"EVIDENCE GRAPH ERROR CAUGHT: {exc}")
        friendly = _friendly_error("evidence_graph", exc)
        emit_event(state, "evidence_graph", "warning",
                   f"Evidence Graph skipped: {friendly}", type_="progress")
        _record_health(state, "evidence_graph", "failed")
        
        # --- DIAGNOSTIC LOGGING ---
        print(f"\\n=== DIAGNOSTIC: EVIDENCE GRAPH FALLBACK ===")
        print(f"Sources passed to Evidence Graph: {len(state.get('fact_check', {}).get('documents', []))}")
        print(f"Verified Claims passed: {len(state.get('claims', {}).get('verified_claims', []))}")
        print(f"Fallback returning: flat graph preserving all sources and claims")
        print("===========================================\\n")
        
        # MINIMAL FIX: Preserve upstream data instead of wiping it
        fc_out = state.get("fact_check", {})
        claims_out = state.get("claims", {})
        
        fallback_sources = [
            {
                "id": f"src_fallback_{abs(hash(doc.get('url', '')))}",
                "url": doc.get('url', ''),
                "domain": doc.get('domain', ''),
                "title": doc.get('title', 'Untitled'),
                "source_type": doc.get('source_type', 'unknown'),
                "quality_score": doc.get('quality_score', 50.0),
                "quality_tier": doc.get('quality_tier', 'Tier 4'),
                "status": doc.get("status", "pending"),
                "extraction_status": doc.get("extraction_status", "unknown")
            }
            for doc in fc_out.get("documents", [])
        ]
        
        fallback_claims = [
            {
                "id": f"claim_fallback_{i}", 
                "text": c.get("claim", ""), 
                "subject": "Fallback Claim"
            }
            for i, c in enumerate(claims_out.get("verified_claims", []))
        ]
        
        fallback_graph = {
            "source_nodes": fallback_sources,
            "claim_nodes": fallback_claims,
            "entity_nodes": [],
            "topic_nodes": [{"id": "topic_0", "name": "Uncategorized Claims"}],
            "edges": [] 
        }
        
        _trace_log(state, "evidence_graph", "after")
        return {"evidence_graph": fallback_graph}

@safe_node("analyst", "analysis", lambda s: AnalystOutput(consensus_findings=[], conflicting_findings=[], emerging_trends=[], research_gaps=[], unique_insights=[], future_predictions=[], high_confidence_conclusions=[], average_confidence=0.0, is_partial=True, verification_coverage=0.0).model_dump())
async def analyst_node(state: ResearchState) -> dict:
    _trace_log(state, "analyst", "before")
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
            consensus_out = await run_consensus_engine(graph_out)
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
        _trace_log(state, "analyst", "after")
        return {"consensus": consensus_dict, "analysis": analysis_dict}

    except Exception as exc:
        friendly = _friendly_error("analyst", exc)
        emit_event(state, "analyst", "warning", friendly, type_="progress")
        _record_health(state, "analyst", "failed")
        _trace_log(state, "analyst", "after")
        return {
            "consensus": empty_consensus.model_dump(),
            "analysis": empty_analysis.model_dump(),
        }


@safe_node("validation_gate", "session_metrics", lambda s: s.get("session_metrics", {}))
async def validation_gate_node(state: ResearchState) -> dict:
    _trace_log(state, "validation_gate", "before")
    emit_event(state, "system", "running", "Validating data integrity...")
    try:
        search_dict = state.get("sources", {})
        extraction_dict = state.get("extraction", {})
        claims_dict = state.get("extracted_claims", {})
        verified_claims_dict = state.get("claims", {})
        consensus_dict = state.get("consensus", {})

        sources_found = len(search_dict.get("sources", []))
        
        # Override sources_used and claims_verified with the actual graph nodes that survived filtering
        graph_dict = state.get("evidence_graph", {})
        
        graph_sources = graph_dict.get("source_nodes", [])
        sources_used = len([s for s in graph_sources if isinstance(s, dict) and s.get("status") == "passed" or getattr(s, "status", None) == "passed"])
        sources_in_graph = len(graph_sources)
        
        claims_extracted = claims_dict.get("total_extracted", 0)
        claims_verified = len(graph_dict.get("claim_nodes", []))
        findings_generated = consensus_dict.get("total_findings", 0)

        coverage = (claims_verified / claims_extracted * 100) if claims_extracted else 0.0
        
        # Integrity Consistency Validator
        if sources_found > 0 and sources_found != sources_in_graph:
             raise ValueError(f"Integrity Error: UI displayed sources ({sources_found}) != report sources ({sources_in_graph}). The registry must remain intact.")
             
        if claims_verified < findings_generated:
             raise ValueError(f"Integrity Error: verified_claims ({claims_verified}) < findings ({findings_generated})")
             
        if findings_generated > 0 and claims_verified == 0:
             raise ValueError("Integrity Error: findings > 0 requires claims > 0")
        
        # Calculate diversity score
        extracted_docs = extraction_dict.get("documents", [])
        unique_categories = set(d.get("source_type", "unknown") for d in extracted_docs if d.get("extraction_status") == "success")
        # Remove 'other' and 'unknown' from counting towards diversity if desired, but here we count any distinct category
        valid_categories = unique_categories - {"other", "unknown"}
        diversity_score = min(100, len(valid_categories) * 20)

        metrics = state.get("session_metrics", {})
        metrics.update({
            "sources_found": sources_found,
            "sources_used": sources_used,
            "claims_extracted": claims_extracted,
            "claims_verified": claims_verified,
            "findings_generated": findings_generated,
            "verification_coverage": coverage,
            "diversity_score": diversity_score,
        })
        
        average_quality_score = state.get("fact_check", {}).get("average_quality_score", 0.0)
        abort_reason = None
        if claims_verified == 0:
            # We no longer abort here so that the Analyst can generate a "minimum viable report"
            emit_event(state, "system", "warning", "0 claims verified. Generating degraded report.", type_="log")
        elif coverage < 10.0:
            emit_event(state, "system", "warning", f"Evidence coverage ({coverage:.1f}%) is very low. Proceeding to degraded generation.", type_="log")
        elif average_quality_score < 30.0:
            emit_event(state, "system", "warning", f"Average source quality score ({average_quality_score:.1f}/100) is low.", type_="log")
            
        if abort_reason:
            emit_event(state, "system", "error", f"Validation failed: {abort_reason}", type_="log")
            metrics["abort_reason"] = abort_reason
            return {"session_metrics": metrics}

        emit_event(state, "system", "info",
                   f"Validation OK — {sources_used} sources, {claims_verified} claims, "
                   f"{coverage:.1f}% coverage", type_="log")
        _trace_log(state, "validation_gate", "after")
        
        # Ensure pipeline completion is properly tracked
        health = state.get("health", {})
        completed_stages = health.get("completed", [])
        total_stages = ["planner", "intent_resolver", "mapper", "search", "extractor", "fact_checker", "claim_extractor", "claim_verifier", "evidence_graph", "analyst", "validation_gate"]
        missing_stages = [s for s in total_stages if s not in completed_stages]
        if missing_stages:
            emit_event(state, "system", "warning", f"Pipeline completion check: Missing stages {missing_stages}", type_="log")
        
        return {"session_metrics": metrics}

    except Exception as exc:
        # Validation failures are non-fatal — log and continue
        emit_event(state, "system", "warning",
                   f"Validation warning: {str(exc)[:120]}. Proceeding to writer.", type_="log")
        _trace_log(state, "validation_gate", "after")
        return {"session_metrics": state.get("session_metrics", {})}


def _writer_fallback(state):
    errs = state.get("health", {}).get("errors", [])
    last_err = errs[-1] if errs else {"message": "Unknown error"}
    return f"# Research Report: {state.get('query', 'Unknown')}\n\n> ⚠ **Research Failure Report**\n\nThe pipeline failed. Error: {last_err['message']}\n"

@safe_node("writer", "report", _writer_fallback)
async def writer_node(state: ResearchState) -> dict:
    _trace_log(state, "writer", "before")
    emit_event(state, "writer", "log", "WRITER_STARTED", type_="log")
    
    abort_reason = state.get("session_metrics", {}).get("abort_reason")
    if abort_reason:
        emit_event(state, "writer", "warning", f"Research Aborted: {abort_reason}", type_="progress")
        raise ValueError(f"abort: {abort_reason}")
        
    emit_event(state, "writer", "running", "Writing research report...")
    _trace_log(state, "Writer (Pre-Execution)")

    print("\\n--- WRITER STATE DUMP ---")
    print(f"state.keys(): {list(state.keys())}")
    for k in ["sources", "extraction", "extracted_claims", "claims", "evidence_graph", "analysis"]:
        v = state.get(k)
        print(f"type(state[{k}]) = {type(v)}")
        if isinstance(v, dict):
            print(f"  keys: {list(v.keys())}")
    print("-------------------------\\n")


    try:
        from agents.writer import run_writer

        planner_out = PlannerOutput(**state.get("planner", {
            "research_goal": state["query"], "tasks": []
        }))
        search_out = SearchOutput(**state.get("sources", {
            "sources": [], "filtered_count": 0, "duration": 0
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

        print(f"\\n=== TRACE METRICS BEFORE WRITER ===")
        print(f"sources_found: {len(search_out.sources)}")
        print(f"filtered_sources: {len(fc_out.documents)}")
        print(f"valid_sources (fc_out): {len([d for d in fc_out.documents if d.status == 'passed'])}")
        print(f"valid_sources (graph): {len([s for s in graph_out.source_nodes if s.status == 'passed'])}")
        print(f"verified_claims: {len(graph_out.claim_nodes)}")
        print(f"findings: {consensus_out.total_findings}")
        print(f"analysis exists: {bool(analyst_out.consensus_findings)}")
        print("===================================\\n")


        report = await asyncio.wait_for(
            run_writer(planner_out, search_out, fc_out, analyst_out, consensus_out, graph_out, cb),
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
                   consensus_stats=consensus_out.model_dump(),
                   sources_stats=state.get("sources", {}),
                   extraction_stats=state.get("extraction", {}),
                   claim_stats=state.get("claims", {}))

        _record_health(state, "writer", "complete")
        _trace_log(state, "writer", "after")
        return {"report": report}

    except Exception as exc:
        friendly = _friendly_error("writer", exc)
        emit_event(state, "writer", "warning", friendly, type_="progress")
        _record_health(state, "writer", "failed")
        _trace_log(state, "writer", "after")
        
        err_msg = str(exc)
        if "abort:" in err_msg or "No sufficient evidence" in err_msg or "Citation validation failed" in err_msg or "hallucination detected" in err_msg.lower():
            # Emit report event so frontend gets the stats before crashing
            emit_event(state, "system", "complete", err_msg, type_="report",
                       ui_metrics={}, 
                       analysis_stats=analyst_out.model_dump() if 'analyst_out' in locals() else {}, 
                       evidence_stats=graph_out.model_dump() if 'graph_out' in locals() else {}, 
                       consensus_stats=consensus_out.model_dump() if 'consensus_out' in locals() else {},
                       sources_stats=state.get("sources", {}),
                       extraction_stats=state.get("extraction", {}),
                       claim_stats=state.get("claims", {}))
            raise exc

        # Return a minimal report instead of crashing for generic LLM errors
        minimal = (
            f"# Research Report: {state['query']}\n\n"
            f"> ⚠ Report generation encountered a problem: {friendly}\n\n"
            f"The pipeline collected data but the final synthesis could not be completed. "
            f"Please check the Findings and Sources tabs for available evidence."
        )
        emit_event(state, "system", "complete", minimal, type_="report",
                   ui_metrics={}, 
                   analysis_stats=analyst_out.model_dump() if 'analyst_out' in locals() else {}, 
                   evidence_stats=graph_out.model_dump() if 'graph_out' in locals() else {}, 
                   consensus_stats=consensus_out.model_dump() if 'consensus_out' in locals() else {},
                   sources_stats=state.get("sources", {}),
                   extraction_stats=state.get("extraction", {}),
                   claim_stats=state.get("claims", {}))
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
