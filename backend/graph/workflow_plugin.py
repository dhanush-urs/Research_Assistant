"""
Production plugin-based LangGraph workflow for Research OS.

Canonical execution order:
START -> planner -> intent_resolver -> mapper -> search -> extractor -> fact_checker
  -> (conditional: claim_extractor if passed > 0 else validation_gate)
  -> claim_verifier -> evidence_graph -> consensus -> analyst -> validation_gate -> writer -> END

Fixes critical production defects:
- Adds "consensus" and "validation_gate" to safe_node state_mapping (consensus previously returned None!)
- Wires validation_gate_node into the production graph
- Propagates asyncio.CancelledError immediately instead of retrying cancelled runs
- Registers agents idempotently once (prevents duplicate re-registration)
- Saves actual Markdown to report.md and structured JSON to report.json
- Commits SQLite UPSERTs cleanly with session_id isolation and academic metadata
- Fixes safe_node writer fallback (was returning `str` type object!)
- Uses deterministic SHA-256 fallback IDs (never Python randomized hash())
- Unwraps AgentOutput vs domain fallback cleanly in every node
- Computes canonical metrics payload shared across SSE, persistence, and UI
"""

import asyncio
import functools
import json
import logging
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, TypedDict

import psutil
from langgraph.graph import END, START, StateGraph
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from config import settings
from core.agent_plugin import AgentInput, AgentOutput, PluginConfig
from core.agent_registry import AgentRegistry
from core.event_bus import EventBus
from db.database import async_session, init_db
from db.models import ClaimModel, EdgeModel, SourceModel
from models.schemas import (
    AnalystOutput,
    ClaimExtractionOutput,
    ClaimVerificationOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    ExtractorOutput,
    FactCheckOutput,
    IntentOutput,
    MapperOutput,
    PlannerOutput,
    SearchOutput,
)
from services.citation_engine import CitationEngine, make_stable_claim_id, make_stable_source_id
from utils.security import redact_secrets, safe_resolve_child_path
from utils.session_manager import session_manager

logger = logging.getLogger(__name__)

event_bus = EventBus()
agent_registry = AgentRegistry(event_bus)
_agents_registered = False
_register_lock = asyncio.Lock()


async def register_agents():
    """Idempotently register all production agent plugins with the global AgentRegistry."""
    global _agents_registered
    async with _register_lock:
        if _agents_registered and len(agent_registry.plugins) >= 11:
            return

        from agents.analyst_plugin import AnalystAgent
        from agents.claim_extractor_plugin import ClaimExtractorAgent
        from agents.claim_verifier_plugin import ClaimVerifierAgent
        from agents.evidence_graph_plugin import EvidenceGraphAgent
        from agents.extractor_plugin import ExtractorAgent
        from agents.fact_checker_plugin import FactCheckerAgent
        from agents.intent_resolver_plugin import IntentResolverAgent
        from agents.mapper_plugin import MapperAgent
        from agents.planner_plugin import PlannerAgent
        from agents.search_plugin import SearchAgent
        from agents.writer_plugin import WriterAgent

        registry_items = [
            ("planner", PlannerAgent),
            ("intent_resolver", IntentResolverAgent),
            ("mapper", MapperAgent),
            ("search", SearchAgent),
            ("extractor", ExtractorAgent),
            ("fact_checker", FactCheckerAgent),
            ("claim_extractor", ClaimExtractorAgent),
            ("claim_verifier", ClaimVerifierAgent),
            ("evidence_graph", EvidenceGraphAgent),
            ("analyst", AnalystAgent),
            ("writer", WriterAgent),
        ]

        for plugin_id, cls in registry_items:
            if await agent_registry.get_plugin(plugin_id) is None:
                cfg = PluginConfig(plugin_id=plugin_id, plugin_type="agent", enabled=True)
                await agent_registry.register_agent(cls(cfg))

        _agents_registered = True


TIMEOUTS: Dict[str, int] = {
    "planner": 120,
    "intent_resolver": 90,
    "mapper": 90,
    "search": 120,
    "extractor": 300,
    "fact_checker": 180,
    "claim_extractor": 600,
    "claim_verifier": 300,
    "evidence_graph": 180,
    "consensus": 240,
    "analyst": 300,
    "validation_gate": 60,
    "writer": 360,
}


class WorkflowHealth(TypedDict, total=False):
    completed: List[str]
    failed: List[str]
    warnings: List[str]
    retries: Dict[str, int]
    errors: List[Dict[str, Any]]
    degraded_mode: bool


class ResearchState(TypedDict, total=False):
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
    last_event_time: float
    health: WorkflowHealth


class AgentFailureError(Exception):
    """Raised when an agent exhausts retries and no safe fallback exists."""

    def __init__(self, agent: str, error_type: str, reason: str, correlation_id: str):
        super().__init__(f"Agent {agent} failed: {reason}")
        self.agent = agent
        self.error_type = error_type
        self.reason = reason
        self.correlation_id = correlation_id


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _extract_dict(result: Any, fallback_dict: dict) -> dict:
    if isinstance(result, AgentOutput) and isinstance(result.result, dict):
        return result.result
    if hasattr(result, "result") and isinstance(getattr(result, "result"), dict):
        return result.result
    if hasattr(result, "model_dump"):
        return result.model_dump()
    if isinstance(result, dict):
        return result
    return fallback_dict


def _run_dir(session_id: str) -> Optional[Path]:
    try:
        base = Path(settings.data_dir) / "research_runs"
        base.mkdir(parents=True, exist_ok=True)
        return safe_resolve_child_path(base, session_id)
    except ValueError:
        return None


def _save_json(run_dir: Optional[Path], filename: str, data: Any):
    if run_dir is None:
        return
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / filename, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)
    except Exception as exc:
        logger.warning(f"Failed to save {filename}: {exc}")


def _save_text(run_dir: Optional[Path], filename: str, text: str):
    if run_dir is None:
        return
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / filename, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception as exc:
        logger.warning(f"Failed to save {filename}: {exc}")


def emit_event(state: ResearchState, agent: str, status: str, message: str, type_: str = "progress", **kwargs):
    safe_message = redact_secrets(str(message))
    event = {
        "type": type_,
        "agent": agent,
        "status": status,
        "message": safe_message,
        "timestamp": _now(),
        **kwargs,
    }
    if type_ == "log":
        state.setdefault("logs", []).append(f"[{event['timestamp']}] {agent}: {safe_message}")
    else:
        state.setdefault("progress", []).append(safe_message)
    state["last_event_time"] = time.time()
    q = state.get("event_queue")
    if q is not None:
        try:
            q.put_nowait(event)
        except Exception:
            pass


def _record_health(state: ResearchState, agent: str, outcome: str, retry_count: int = 0):
    h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []})
    if outcome == "complete":
        if agent not in h["completed"]:
            h["completed"].append(agent)
        if agent in h["failed"]:
            h["failed"].remove(agent)
    elif outcome == "failed":
        if agent not in h["failed"]:
            h["failed"].append(agent)
    if retry_count:
        h["retries"][agent] = retry_count
    try:
        emit_event(state, "system", "health", json.dumps(h), type_="log")
    except Exception:
        pass


def compute_canonical_metrics(state: ResearchState) -> Dict[str, Any]:
    """Single canonical metrics calculation shared by validation gate, SSE, persistence, and UI."""
    search_sources = state.get("sources", {}).get("sources", []) or []
    filtered_out = int(state.get("sources", {}).get("filtered_count", 0) or 0)
    extraction = state.get("extraction", {}) or {}
    ext_docs = extraction.get("documents", []) or []
    fc = state.get("fact_check", {}) or {}
    fc_docs = fc.get("documents", []) or []
    extracted_claims = state.get("extracted_claims", {}).get("claims", []) or []
    claims_state = state.get("claims", {}) or {}
    verified_claims = claims_state.get("verified_claims", []) or []
    conflict_claims = claims_state.get("conflicts", []) or []
    graph = state.get("evidence_graph", {}) or {}
    graph_sources = graph.get("source_nodes", []) or []
    graph_claims = graph.get("claim_nodes", []) or []
    graph_edges = graph.get("edges", []) or []
    graph_topics = graph.get("topic_nodes", []) or []
    consensus = state.get("consensus", {}) or {}
    analysis = state.get("analysis", {}) or {}
    report_text = state.get("report", "") or ""

    def _status_of(d):
        return d.get("status") if isinstance(d, dict) else getattr(d, "status", None)

    sources_accepted = len([d for d in fc_docs if _status_of(d) == "passed"])
    sources_rejected = len([d for d in fc_docs if _status_of(d) == "rejected"])

    # Citation stats from body
    citation_stats = {"bibliography_entries": 0, "unique_cited_sources": 0, "citation_occurrences": 0}
    try:
        source_nodes = [
            s if hasattr(s, "url") else None for s in graph_sources
        ]
        if all(x is not None for x in source_nodes) and source_nodes:
            eng = CitationEngine(source_nodes, passed_only=True)
            cs = eng.validate_citations(report_text)
            citation_stats = {
                "bibliography_entries": cs["total_bibliography_entries"],
                "unique_cited_sources": cs["unique_cited_sources"],
                "citation_occurrences": cs["citation_occurrences"],
            }
        else:
            from models.schemas import SourceNode
            sn = [SourceNode(**s) for s in graph_sources if isinstance(s, dict) and s.get("url")]
            eng = CitationEngine(sn, passed_only=True)
            cs = eng.validate_citations(report_text)
            citation_stats = {
                "bibliography_entries": cs["total_bibliography_entries"],
                "unique_cited_sources": cs["unique_cited_sources"],
                "citation_occurrences": cs["citation_occurrences"],
            }
    except Exception:
        pass

    linked_claims = len({
        e.get("target_id") for e in graph_edges
        if isinstance(e, dict) and e.get("relationship") in ("SUPPORTS", "CONTRADICTS")
    })
    total_graph_claims = len(graph_claims)
    evidence_coverage = round((linked_claims / total_graph_claims) * 100.0, 1) if total_graph_claims > 0 else 0.0

    unique_domains = len({
        (s.get("domain") or "").lower().replace("www.", "")
        for s in graph_sources
        if isinstance(s, dict) and s.get("status") == "passed" and s.get("domain")
    })

    return {
        "sources_found": len(search_sources),
        "sources_filtered_out_search": filtered_out,
        "unique_sources": len(search_sources),
        "documents_attempted": int(extraction.get("total_attempted", len(ext_docs)) or 0),
        "documents_extracted": int(extraction.get("total_successful", 0) or 0),
        "documents_failed": max(
            0,
            int(extraction.get("total_attempted", len(ext_docs)) or 0)
            - int(extraction.get("total_successful", 0) or 0),
        ),
        "words_extracted": int(extraction.get("total_words_extracted", 0) or 0),
        "sources_accepted": sources_accepted,
        "sources_rejected": sources_rejected,
        "claims_extracted": len(extracted_claims),
        "claims_verified": len(verified_claims),
        "claims_contradicted": len(conflict_claims),
        "evidence_nodes": len(graph_sources) + len(graph_claims),
        "evidence_source_nodes": len(graph_sources),
        "evidence_claim_nodes": len(graph_claims),
        "evidence_edges": len(graph_edges),
        "clusters": len(graph_topics),
        "findings": int(consensus.get("total_findings", 0) or 0),
        "consensus_findings": len(consensus.get("consensus_findings", []) or []),
        "disputed_findings": len(consensus.get("disputed_findings", []) or []),
        "emerging_findings": len(consensus.get("emerging_findings", []) or []),
        "average_quality_score": round(float(fc.get("average_quality_score", 0.0) or 0.0), 1),
        "average_confidence": round(float(analysis.get("average_confidence", 0.0) or 0.0), 1),
        "evidence_coverage": evidence_coverage,
        "unique_domains": unique_domains,
        **citation_stats,
        "provider_failures": len(state.get("health", {}).get("errors", []) or []),
    }


def _trace_log(state: dict, node_name: str, phase: str = "after"):
    metrics = compute_canonical_metrics(state)
    health = state.get("health", {})
    trace_data = {
        "session_id": state.get("session_id"),
        "stage": node_name,
        "phase": phase,
        "timestamp": _now(),
        "metrics": metrics,
        "health": {
            "completed": health.get("completed", []),
            "failed": health.get("failed", []),
            "warnings_count": len(health.get("warnings", [])),
            "errors_count": len(health.get("errors", [])),
        },
    }
    emit_event(state, "system", "trace", json.dumps(trace_data), type_="log")


def _friendly_error(agent: str, exc: Exception) -> str:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return f"{agent.replace('_', ' ').title()} timed out. Continuing with fallback strategy."
    if isinstance(exc, asyncio.CancelledError):
        return f"{agent.replace('_', ' ').title()} was cancelled."
    short = redact_secrets(str(exc)).split("\n")[0][:120]
    return f"{agent.replace('_', ' ').title()} encountered {type(exc).__name__}: {short}."


async def _run_agent(
    state: ResearchState,
    agent: str,
    coro_factory,
    fallback_result: Any,
    on_success=None,
    on_failure=None,
    max_retries: int = 1,
) -> Any:
    """Run coro_factory() with timeout & bounded retry. Always propagates CancelledError."""
    timeout = TIMEOUTS.get(agent, 60)
    last_exc: Optional[Exception] = None
    retry_count = 0

    for attempt in range(1, max_retries + 2):
        try:
            result = await asyncio.wait_for(coro_factory(), timeout=timeout)
            _record_health(state, agent, "complete", retry_count)
            return result
        except asyncio.CancelledError:
            # NEVER swallow or retry cancellations!
            raise
        except Exception as exc:
            last_exc = exc
            friendly = _friendly_error(agent, exc)
            if attempt <= max_retries:
                retry_count += 1
                delay = 0.5 * attempt
                emit_event(state, agent, "warning", f"Attempt {attempt} failed — retrying in {delay:.1f}s ({friendly})", type_="log")
                _record_health(state, agent, "retry", retry_count)
                await asyncio.sleep(delay)
                continue

            h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []})
            h.setdefault("errors", []).append({
                "stage": agent,
                "type": type(exc).__name__,
                "message": redact_secrets(str(exc))[:300],
            })
            h.setdefault("warnings", []).append(friendly)
            _record_health(state, agent, "failed", retry_count)
            emit_event(state, agent, "warning", friendly, type_="progress")
            emit_event(state, agent, "error", friendly, type_="log")

            if fallback_result is not None:
                return fallback_result
            raise AgentFailureError(
                agent=agent,
                error_type=type(exc).__name__,
                reason=friendly,
                correlation_id=state.get("session_id", "unknown"),
            ) from exc

    if fallback_result is not None:
        return fallback_result
    raise AgentFailureError(
        agent=agent,
        error_type=type(last_exc).__name__ if last_exc else "Unknown",
        reason="Retries exhausted",
        correlation_id=state.get("session_id", "unknown"),
    ) from last_exc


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


_STATE_MAPPING = {
    "planner": "PLANNING",
    "intent_resolver": "PLANNING",
    "mapper": "PLANNING",
    "search": "SEARCHING",
    "extractor": "EXTRACTING",
    "fact_checker": "FACT_CHECKING",
    "claim_extractor": "CLAIM_EXTRACTION",
    "claim_verifier": "CLAIM_VERIFICATION",
    "evidence_graph": "ANALYZING",
    "consensus": "ANALYZING",
    "analyst": "ANALYZING",
    "validation_gate": "VALIDATING",
    "writer": "WRITING",
}


def safe_node(agent_name: str, fallback_key: str, fallback_factory):
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(state: ResearchState):
            mapped = _STATE_MAPPING.get(agent_name, "RUNNING")
            emit_event(state, "system", mapped, f"Entering {mapped} state", type_="state")
            _check_memory(state, agent_name, "before")
            try:
                result = await func(state)
                _check_memory(state, agent_name, "after")
                return result
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error_msg = redact_secrets(f"{agent_name} crashed: {type(exc).__name__}: {str(exc)[:200]}")
                h = state.setdefault("health", {"completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []})
                h.setdefault("errors", []).append({
                    "stage": agent_name,
                    "type": type(exc).__name__,
                    "message": redact_secrets(str(exc))[:300],
                })
                _record_health(state, agent_name, "failed")
                emit_event(state, agent_name, "error", error_msg, type_="log")
                emit_event(state, agent_name, "warning", error_msg, type_="progress")
                raise
        return wrapper
    return decorator


def _build_fallback_graph(state: ResearchState) -> dict:
    fc_out = state.get("fact_check", {}) or {}
    claims_out = state.get("claims", {}) or {}
    fallback_sources = []
    for doc in fc_out.get("documents", []):
        if not isinstance(doc, dict):
            continue
        url = doc.get("url", "")
        domain = doc.get("domain", "")
        fallback_sources.append({
            "id": make_stable_source_id(url, domain),
            "url": url,
            "domain": domain,
            "title": doc.get("title", "Untitled"),
            "source_type": doc.get("source_type", "unknown"),
            "quality_score": float(doc.get("quality_score", 50.0) or 50.0),
            "quality_tier": doc.get("quality_tier", "Tier 4"),
            "status": doc.get("status", "pending"),
            "extraction_status": doc.get("extraction_status", "unknown"),
            "authors": list(doc.get("authors") or []),
            "publication_year": doc.get("publication_year"),
            "doi": doc.get("doi"),
            "venue": doc.get("venue"),
            "pdf_url": doc.get("pdf_url"),
        })
    fallback_claims = []
    for c in claims_out.get("verified_claims", []):
        if not isinstance(c, dict):
            continue
        text = c.get("claim", "")
        first_src = (c.get("supporting_sources") or [""])[0]
        fallback_claims.append({
            "id": make_stable_claim_id(text, first_src),
            "text": text,
            "subject": "Fallback Claim",
            "verification_status": c.get("verification_status", "unverified"),
            "confidence": float(c.get("confidence", 0.0) or 0.0),
        })
    return {
        "source_nodes": fallback_sources,
        "claim_nodes": fallback_claims,
        "entity_nodes": [],
        "topic_nodes": [{"id": "topic_0", "name": "Uncategorized Claims"}] if fallback_claims else [],
        "edges": [],
    }


def _writer_error_report(state: ResearchState) -> str:
    return (
        f"# Research Report: {state.get('query', 'Unknown')}\n\n"
        "> ⚠ **Research Failure Report**\n\n"
        "The report writer could not complete generation due to a system error."
    )


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

@safe_node("planner", "planner", lambda s: PlannerOutput(research_goal=s.get("query", ""), tasks=[]).model_dump())
async def planner_node(state: ResearchState) -> dict:
    _trace_log(state, "planner", "before")
    t0 = time.time()
    emit_event(state, "planner", "log", "PLANNER_STARTED", type_="log")
    emit_event(state, "planner", "running", "Planning research strategy...")

    async def _invoke():
        return await agent_registry.execute_agent("planner", AgentInput(query=state["query"], session_id=state["session_id"]))

    result = await _run_agent(state, "planner", _invoke, fallback_result=None, max_retries=1)
    planner_dict = _extract_dict(result, {"research_goal": state["query"], "tasks": [], "is_comparison_query": False})
    _save_json(_run_dir(state["session_id"]), "planner.json", planner_dict)
    emit_event(state, "planner", "complete", f"Planned {len(planner_dict.get('tasks', []))} tasks", metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "planner", "after")
    return {"planner": planner_dict}


@safe_node("intent_resolver", "intent", lambda s: IntentOutput(user_query=s.get("query", ""), resolved_topic=s.get("query", ""), domain="general", aliases=[], scale="medium").model_dump())
async def intent_node(state: ResearchState) -> dict:
    _trace_log(state, "intent_resolver", "before")
    t0 = time.time()
    emit_event(state, "intent_resolver", "running", "Resolving topic intent...")
    fallback_intent = IntentOutput(
        user_query=state["query"], resolved_topic=state["query"], domain="general", aliases=[], scale="medium"
    )

    async def _invoke():
        return await agent_registry.execute_agent("intent_resolver", AgentInput(query=state["query"], session_id=state["session_id"]))

    result = await _run_agent(state, "intent_resolver", _invoke, fallback_result=fallback_intent, max_retries=1)
    intent_dict = _extract_dict(result, fallback_intent.model_dump())
    _save_json(_run_dir(state["session_id"]), "intent.json", intent_dict)
    emit_event(state, "intent_resolver", "complete", f"Resolved to: {intent_dict.get('resolved_topic', state['query'])}", metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "intent_resolver", "after")
    return {"intent": intent_dict}


@safe_node("mapper", "mapper", lambda s: MapperOutput(topic=s.get("query", ""), subtopics=[s.get("query", "")]).model_dump())
async def mapper_node(state: ResearchState) -> dict:
    _trace_log(state, "mapper", "before")
    t0 = time.time()
    emit_event(state, "mapper", "log", "MAPPER_STARTED", type_="log")
    emit_event(state, "mapper", "running", "Mapping research subtopics...")
    query = state.get("intent", {}).get("resolved_topic") or state["query"]
    fallback_mapper = MapperOutput(topic=query, subtopics=[query])

    async def _invoke():
        return await agent_registry.execute_agent("mapper", AgentInput(query=query, context={"intent": state.get("intent")}, session_id=state["session_id"]))

    result = await _run_agent(state, "mapper", _invoke, fallback_result=fallback_mapper, max_retries=1)
    mapper_dict = _extract_dict(result, fallback_mapper.model_dump())
    _save_json(_run_dir(state["session_id"]), "mapper.json", mapper_dict)
    emit_event(state, "mapper", "complete", f"Generated {len(mapper_dict.get('subtopics', []))} subtopics", metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "mapper", "after")
    return {"mapper": mapper_dict}


@safe_node("search", "sources", lambda s: SearchOutput(sources=[], filtered_count=0, duration=0).model_dump())
async def search_node(state: ResearchState) -> dict:
    _trace_log(state, "search", "before")
    emit_event(state, "search", "log", "SEARCH_STARTED", type_="log")
    emit_event(state, "search", "running", "Gathering web and academic sources...")
    fallback_search = SearchOutput(sources=[], filtered_count=0, duration=0)

    async def _invoke():
        return await agent_registry.execute_agent(
            "search",
            AgentInput(query=state["query"], context={"mapper": state.get("mapper"), "planner": state.get("planner")}, session_id=state["session_id"]),
        )

    result = await _run_agent(state, "search", _invoke, fallback_result=fallback_search, max_retries=1)
    sources_dict = _extract_dict(result, fallback_search.model_dump())
    _save_json(_run_dir(state["session_id"]), "sources.json", sources_dict)
    n = len(sources_dict.get("sources", []))
    emit_event(state, "search", "complete", f"Found {n} unique sources", metrics={"sources_found": n, "duration": sources_dict.get("duration", 0)})
    _trace_log(state, "search", "after")
    return {"sources": sources_dict}


@safe_node("extractor", "extraction", lambda s: ExtractorOutput(documents=[], total_attempted=0, total_successful=0, total_words_extracted=0, duration=0).model_dump())
async def extractor_node(state: ResearchState) -> dict:
    _trace_log(state, "extractor", "before")
    emit_event(state, "extractor", "log", "EXTRACTOR_STARTED", type_="log")
    emit_event(state, "extractor", "running", "Extracting document contents...")
    fallback_ext = ExtractorOutput(documents=[], total_attempted=0, total_successful=0, total_words_extracted=0, duration=0)
    sources_list = state.get("sources", {}).get("sources", [])

    async def _invoke():
        return await agent_registry.execute_agent("extractor", AgentInput(query=state["query"], context={"sources": sources_list}, session_id=state["session_id"]))

    result = await _run_agent(state, "extractor", _invoke, fallback_result=fallback_ext, max_retries=1)
    ext_dict = _extract_dict(result, fallback_ext.model_dump())
    _save_json(_run_dir(state["session_id"]), "documents.json", ext_dict)

    words = int(ext_dict.get("total_words_extracted", 0) or 0)
    successful = int(ext_dict.get("total_successful", 0) or 0)
    attempted = int(ext_dict.get("total_attempted", 0) or 0)
    metrics_payload = {
        "words_extracted": words,
        "sources_extracted": successful,
        "documents_attempted": attempted,
        "duration": ext_dict.get("duration", 0),
    }
    if words < 500:
        emit_event(state, "extractor", "warning", f"Low evidence warning: {words} words extracted from {successful}/{attempted} sources.", type_="progress", metrics=metrics_payload)
    else:
        emit_event(state, "extractor", "complete", f"Extracted {words:,} words from {successful}/{attempted} sources", metrics=metrics_payload)
    _trace_log(state, "extractor", "after")
    return {"extraction": ext_dict}


@safe_node("fact_checker", "fact_check", lambda s: FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0).model_dump())
async def fact_checker_node(state: ResearchState) -> dict:
    _trace_log(state, "fact_checker", "before")
    t0 = time.time()
    emit_event(state, "fact_checker", "running", "Assessing source credibility and relevance...")
    ext_dict = state.get("extraction", {})
    fallback_fc = FactCheckOutput(documents=[], rejected_documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0)

    async def _invoke():
        return await agent_registry.execute_agent(
            "fact_checker",
            AgentInput(query=state["query"], context={"extractor": ext_dict, "planner": state.get("planner")}, session_id=state["session_id"]),
        )

    result = await _run_agent(state, "fact_checker", _invoke, fallback_result=fallback_fc, max_retries=1)
    fact_dict = _extract_dict(result, fallback_fc.model_dump())
    _save_json(_run_dir(state["session_id"]), "fact_check_results.json", fact_dict)

    passed = len([d for d in fact_dict.get("documents", []) if isinstance(d, dict) and d.get("status") == "passed"])
    rejected = len([d for d in fact_dict.get("documents", []) if isinstance(d, dict) and d.get("status") == "rejected"])
    emit_event(
        state,
        "fact_checker",
        "complete",
        f"{passed} sources accepted, {rejected} rejected (avg quality: {int(fact_dict.get('average_quality_score', 0))})",
        metrics={"sources_filtered": rejected, "duration": int(time.time() - t0)},
    )
    _trace_log(state, "fact_checker", "after")
    return {"fact_check": fact_dict}


@safe_node("claim_extractor", "extracted_claims", lambda s: ClaimExtractionOutput(claims=[], total_extracted=0, duration=0).model_dump())
async def claim_extractor_node(state: ResearchState) -> dict:
    _trace_log(state, "claim_extractor", "before")
    emit_event(state, "claim_extractor", "running", "Extracting atomic claims from accepted sources...")
    fallback_ce = ClaimExtractionOutput(claims=[], total_extracted=0, duration=0)

    async def _invoke():
        return await agent_registry.execute_agent(
            "claim_extractor",
            AgentInput(query=state["query"], context={"fact_checker": state.get("fact_check")}, session_id=state["session_id"]),
        )

    result = await _run_agent(state, "claim_extractor", _invoke, fallback_result=fallback_ce, max_retries=1)
    claims_dict = _extract_dict(result, fallback_ce.model_dump())
    _save_json(_run_dir(state["session_id"]), "extracted_claims.json", claims_dict)
    n = int(claims_dict.get("total_extracted", len(claims_dict.get("claims", []))))
    if n < 5:
        emit_event(state, "claim_extractor", "warning", f"Only {n} claims extracted; evidence base is thin.", type_="progress", metrics={"claims_extracted": n})
    else:
        emit_event(state, "claim_extractor", "complete", f"Extracted {n} atomic claims", metrics={"claims_extracted": n, "duration": claims_dict.get("duration", 0)})
    _trace_log(state, "claim_extractor", "after")
    return {"extracted_claims": claims_dict}


@safe_node("claim_verifier", "claims", lambda s: ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0, duration=0).model_dump())
async def claim_verifier_node(state: ResearchState) -> dict:
    _trace_log(state, "claim_verifier", "before")
    t0 = time.time()
    emit_event(state, "claim_verifier", "running", "Verifying claims across independent sources...")
    fallback_cv = ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0, duration=0)

    async def _invoke():
        return await agent_registry.execute_agent(
            "claim_verifier",
            AgentInput(
                query=state["query"],
                context={"fact_checker": state.get("fact_check"), "claim_extractor": state.get("extracted_claims")},
                session_id=state["session_id"],
            ),
        )

    result = await _run_agent(state, "claim_verifier", _invoke, fallback_result=fallback_cv, max_retries=1)
    cv_dict = _extract_dict(result, fallback_cv.model_dump())
    _save_json(_run_dir(state["session_id"]), "verified_claims.json", cv_dict)
    n = len(cv_dict.get("verified_claims", []))
    c = len(cv_dict.get("conflicts", []))
    emit_event(state, "claim_verifier", "complete", f"Verified {n} canonical claims ({c} conflicts)", metrics={"claims_verified": n, "duration": int(time.time() - t0)})
    _trace_log(state, "claim_verifier", "after")
    return {"claims": cv_dict}


@safe_node("evidence_graph", "evidence_graph", lambda s: {"source_nodes": [], "claim_nodes": [], "entity_nodes": [], "topic_nodes": [], "edges": []})
async def evidence_graph_builder_node(state: ResearchState) -> dict:
    _trace_log(state, "evidence_graph", "before")
    t0 = time.time()
    emit_event(state, "evidence_graph", "running", "Building evidence graph and topic clusters...")
    empty_graph = {"source_nodes": [], "claim_nodes": [], "entity_nodes": [], "topic_nodes": [], "edges": []}
    graph_dict = empty_graph
    used_fallback = False

    try:
        result = await asyncio.wait_for(
            agent_registry.execute_agent(
                "evidence_graph",
                AgentInput(
                    query=state["query"],
                    context={"fact_checker": state.get("fact_check"), "claim_verifier": state.get("claims")},
                    session_id=state["session_id"],
                ),
            ),
            timeout=TIMEOUTS["evidence_graph"],
        )
        extracted = _extract_dict(result, empty_graph)
        if getattr(result, "status", "") == "error" or (getattr(result, "metadata", None) or {}).get("fallback"):
            err_detail = (getattr(result, "metadata", None) or {}).get("error", "Unknown error")
            if "required in context" in str(err_detail).lower():
                graph_dict = empty_graph
            else:
                graph_dict = _build_fallback_graph(state)
            used_fallback = True
            emit_event(state, "evidence_graph", "warning", f"Evidence Graph degraded: {redact_secrets(str(err_detail))[:100]}", type_="log")
            _record_health(state, "evidence_graph", "failed")
        else:
            graph_dict = extracted
            _record_health(state, "evidence_graph", "complete")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        used_fallback = True
        graph_dict = _build_fallback_graph(state)
        _record_health(state, "evidence_graph", "failed")
        emit_event(state, "evidence_graph", "warning", f"Evidence Graph fallback active: {_friendly_error('evidence_graph', exc)}", type_="log")

    _save_json(_run_dir(state["session_id"]), "evidence_graph.json", graph_dict)

    # Persist graph to SQLite with full UPSERTs AND await db.commit()!
    try:
        await init_db()
        session_id = state.get("session_id")
        async with async_session() as db:
            for src in graph_dict.get("source_nodes", []):
                if not isinstance(src, dict) or not src.get("url"):
                    continue
                stmt = sqlite_insert(SourceModel).values(
                    id=src["id"],
                    session_id=session_id,
                    url=src["url"],
                    domain=src.get("domain", ""),
                    title=src.get("title", ""),
                    source_type=src.get("source_type", "unknown"),
                    quality_score=float(src.get("quality_score", 0.0) or 0.0),
                    credibility_score=float(src.get("credibility_score", 0.0) or 0.0),
                    is_peer_reviewed=bool(src.get("is_peer_reviewed", False)),
                    authors_json=json.dumps(src.get("authors") or []),
                    publication_year=src.get("publication_year"),
                    doi=src.get("doi"),
                    venue=src.get("venue"),
                    pdf_url=src.get("pdf_url"),
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=["url"],
                    set_=dict(
                        domain=src.get("domain", ""),
                        title=src.get("title", ""),
                        source_type=src.get("source_type", "unknown"),
                        quality_score=float(src.get("quality_score", 0.0) or 0.0),
                        credibility_score=float(src.get("credibility_score", 0.0) or 0.0),
                        is_peer_reviewed=bool(src.get("is_peer_reviewed", False)),
                        authors_json=json.dumps(src.get("authors") or []),
                        publication_year=src.get("publication_year"),
                        doi=src.get("doi"),
                        venue=src.get("venue"),
                        pdf_url=src.get("pdf_url"),
                    ),
                )
                await db.execute(stmt)

            for claim in graph_dict.get("claim_nodes", []):
                if not isinstance(claim, dict) or not claim.get("id"):
                    continue
                stmt = sqlite_insert(ClaimModel).values(
                    id=claim["id"],
                    session_id=session_id,
                    source_id=claim.get("source_id"),
                    atomic_statement=claim.get("text", ""),
                    exact_quote=claim.get("exact_quote", ""),
                    subject=claim.get("subject", ""),
                    verification_status=claim.get("verification_status"),
                    confidence=claim.get("confidence"),
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=["id"],
                    set_=dict(
                        atomic_statement=claim.get("text", ""),
                        subject=claim.get("subject", ""),
                        verification_status=claim.get("verification_status"),
                        confidence=claim.get("confidence"),
                    ),
                )
                await db.execute(stmt)

            for edge in graph_dict.get("edges", []):
                if not isinstance(edge, dict) or not edge.get("source_id") or not edge.get("target_id"):
                    continue
                rel = edge.get("relationship", "RELATES_TO")
                edge_id = f"{edge['source_id']}_{edge['target_id']}_{rel}"
                stmt = sqlite_insert(EdgeModel).values(
                    id=edge_id,
                    session_id=session_id,
                    source_id=edge["source_id"],
                    target_id=edge["target_id"],
                    relationship_type=rel,
                    confidence=float(edge.get("weight", 1.0) or 1.0),
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=["id"],
                    set_=dict(
                        relationship_type=rel,
                        confidence=float(edge.get("weight", 1.0) or 1.0),
                    ),
                )
                await db.execute(stmt)

            await db.commit()
    except Exception as exc:
        emit_event(state, "evidence_graph", "warning", f"Database persistence warning: {redact_secrets(str(exc))[:120]}", type_="log")

    status_label = "warning" if used_fallback else "complete"
    emit_event(
        state,
        "evidence_graph",
        status_label,
        f"Graph {'degraded (upstream preserved)' if used_fallback else 'built'}: {len(graph_dict.get('source_nodes', []))} sources, {len(graph_dict.get('claim_nodes', []))} claims, {len(graph_dict.get('topic_nodes', []))} clusters",
        metrics={"duration": int(time.time() - t0)},
    )
    _trace_log(state, "evidence_graph", "after")
    return {"evidence_graph": graph_dict}


@safe_node("consensus", "consensus", lambda s: {"consensus_findings": [], "emerging_findings": [], "disputed_findings": [], "total_findings": 0})
async def consensus_node(state: ResearchState) -> dict:
    _trace_log(state, "consensus", "before")
    t0 = time.time()
    emit_event(state, "consensus", "running", "Synthesizing consensus and analyzing contradictions...")

    from agents.consensus_engine import run_consensus_engine

    empty_consensus = {"consensus_findings": [], "emerging_findings": [], "disputed_findings": [], "total_findings": 0}
    graph_out = state.get("evidence_graph", {})
    if not isinstance(graph_out, dict):
        graph_out = getattr(graph_out, "model_dump", lambda: {})()

    try:
        eg_out = EvidenceGraphOutput(**graph_out) if graph_out else EvidenceGraphOutput(source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
        consensus_out = await asyncio.wait_for(run_consensus_engine(eg_out), timeout=TIMEOUTS["consensus"])
        consensus_dict = consensus_out.model_dump()
        _record_health(state, "consensus", "complete")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _record_health(state, "consensus", "failed")
        emit_event(state, "consensus", "warning", f"Consensus engine degraded: {redact_secrets(str(exc))[:120]}", type_="log")
        consensus_dict = empty_consensus

    _save_json(_run_dir(state["session_id"]), "consensus.json", consensus_dict)
    emit_event(state, "consensus", "complete", f"Consensus produced {consensus_dict.get('total_findings', 0)} findings", metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "consensus", "after")
    return {"consensus": consensus_dict}


@safe_node("analyst", "analysis", lambda s: AnalystOutput(consensus_findings=[], conflicting_findings=[], emerging_trends=[], research_gaps=[], unique_insights=[], future_predictions=[], high_confidence_conclusions=[], average_confidence=0.0, is_partial=True).model_dump())
async def analyst_node(state: ResearchState) -> dict:
    _trace_log(state, "analyst", "before")
    t0 = time.time()
    emit_event(state, "analyst", "running", "Performing meta-analysis...")

    fallback_analyst = AnalystOutput(
        consensus_findings=[], conflicting_findings=[], emerging_trends=[],
        research_gaps=[], unique_insights=[], future_predictions=[],
        high_confidence_conclusions=[], average_confidence=0.0, is_partial=True,
    )

    async def _invoke():
        return await agent_registry.execute_agent(
            "analyst",
            AgentInput(
                query=state["query"],
                context={"consensus": state.get("consensus"), "evidence_graph": state.get("evidence_graph")},
                session_id=state["session_id"],
            ),
        )

    result = await _run_agent(state, "analyst", _invoke, fallback_result=fallback_analyst, max_retries=1)
    analysis_dict = _extract_dict(result, fallback_analyst.model_dump())
    _save_json(_run_dir(state["session_id"]), "analyst.json", analysis_dict)
    emit_event(state, "analyst", "complete", "Meta-analysis complete", metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "analyst", "after")
    return {"analysis": analysis_dict}


@safe_node("validation_gate", "session_metrics", lambda s: s.get("session_metrics", {}))
async def validation_gate_node(state: ResearchState) -> dict:
    _trace_log(state, "validation_gate", "before")
    emit_event(state, "validation_gate", "running", "Validating evidence integrity and metrics...")

    metrics = compute_canonical_metrics(state)
    warnings: List[str] = []

    if metrics["sources_accepted"] == 0:
        warnings.append("No accepted sources passed fact checking.")
    if metrics["evidence_claim_nodes"] == 0:
        warnings.append("No verified claims recorded in evidence graph.")
    if metrics["findings"] == 0:
        warnings.append("Zero multi-source consensus findings passed thresholds.")
    if metrics["evidence_coverage"] < 20.0 and metrics["evidence_claim_nodes"] > 0:
        warnings.append(f"Low evidence coverage ({metrics['evidence_coverage']:.1f}%).")
    if metrics["average_quality_score"] < 30.0 and metrics["sources_accepted"] > 0:
        warnings.append(f"Low average source quality ({metrics['average_quality_score']:.1f}/100).")

    metrics["validation_warnings"] = warnings
    metrics["structural_integrity"] = "pass" if metrics["sources_accepted"] > 0 else "insufficient_evidence"
    metrics["research_completeness"] = (
        "complete" if (metrics["sources_accepted"] >= 3 and metrics["findings"] >= 1)
        else ("partial" if metrics["sources_accepted"] > 0 else "incomplete")
    )

    _record_health(state, "validation_gate", "complete")
    emit_event(
        state,
        "validation_gate",
        "complete" if not warnings else "warning",
        f"Validation: {metrics['sources_accepted']} accepted sources, {metrics['evidence_claim_nodes']} claims, {metrics['findings']} findings, {metrics['evidence_coverage']:.1f}% coverage",
        metrics=metrics,
    )
    _save_json(_run_dir(state["session_id"]), "validation_metrics.json", metrics)
    _trace_log(state, "validation_gate", "after")
    return {"session_metrics": metrics}


@safe_node("writer", "report", _writer_error_report)
async def writer_node(state: ResearchState) -> dict:
    _trace_log(state, "writer", "before")
    t0 = time.time()
    emit_event(state, "writer", "running", "Generating research report...")
    fallback_report = _writer_error_report(state)

    async def _invoke():
        return await agent_registry.execute_agent(
            "writer",
            AgentInput(
                query=state["query"],
                context={
                    "planner": state.get("planner"),
                    "intent": state.get("intent"),
                    "mapper": state.get("mapper"),
                    "search": state.get("sources"),
                    "fact_checker": state.get("fact_check"),
                    "extracted_claims": state.get("extracted_claims"),
                    "claims": state.get("claims"),
                    "analyst": state.get("analysis"),
                    "consensus": state.get("consensus"),
                    "evidence_graph": state.get("evidence_graph"),
                    "validation": state.get("session_metrics"),
                },
                session_id=state["session_id"],
            ),
        )

    result = await _run_agent(state, "writer", _invoke, fallback_result=fallback_report, max_retries=1)
    if isinstance(result, str):
        report = result
    elif hasattr(result, "result") and isinstance(result.result, dict):
        report = result.result.get("report", fallback_report)
    elif hasattr(result, "result") and isinstance(result.result, str):
        report = result.result
    else:
        report = fallback_report

    run_dir = _run_dir(state["session_id"])
    # Write actual Markdown to report.md and structured JSON to report.json!
    _save_text(run_dir, "report.md", report)
    _save_json(run_dir, "report.json", {"report": report, "session_id": state["session_id"], "query": state["query"]})

    emit_event(state, "writer", "complete", "Research report generated", metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "writer", "after")
    return {"report": report}


def _check_sources(state: ResearchState) -> str:
    fact_dict = state.get("fact_check", {}) or {}
    passed = len([d for d in fact_dict.get("documents", []) if isinstance(d, dict) and d.get("status") == "passed"])
    if passed == 0:
        return "validation_gate"
    return "claim_extractor"


async def run_workflow(session_id: str, query: str, emit_cb=None, event_queue: asyncio.Queue = None) -> dict:
    """Execute the canonical production research workflow via LangGraph + AgentRegistry."""
    await register_agents()

    workflow = StateGraph(ResearchState)
    workflow.add_node("planner", planner_node)
    workflow.add_node("intent_resolver", intent_node)
    workflow.add_node("mapper", mapper_node)
    workflow.add_node("search", search_node)
    workflow.add_node("extractor", extractor_node)
    workflow.add_node("fact_checker", fact_checker_node)
    workflow.add_node("claim_extractor", claim_extractor_node)
    workflow.add_node("claim_verifier", claim_verifier_node)
    workflow.add_node("evidence_graph", evidence_graph_builder_node)
    workflow.add_node("consensus", consensus_node)
    workflow.add_node("analyst", analyst_node)
    workflow.add_node("validation_gate", validation_gate_node)
    workflow.add_node("writer", writer_node)

    workflow.add_edge(START, "planner")
    workflow.add_edge("planner", "intent_resolver")
    workflow.add_edge("intent_resolver", "mapper")
    workflow.add_edge("mapper", "search")
    workflow.add_edge("search", "extractor")
    workflow.add_edge("extractor", "fact_checker")
    workflow.add_conditional_edges(
        "fact_checker",
        _check_sources,
        {"claim_extractor": "claim_extractor", "validation_gate": "validation_gate"},
    )
    workflow.add_edge("claim_extractor", "claim_verifier")
    workflow.add_edge("claim_verifier", "evidence_graph")
    workflow.add_edge("evidence_graph", "consensus")
    workflow.add_edge("consensus", "analyst")
    workflow.add_edge("analyst", "validation_gate")
    workflow.add_edge("validation_gate", "writer")
    workflow.add_edge("writer", END)

    compiled = workflow.compile()

    initial_state: ResearchState = {
        "session_id": session_id,
        "query": query,
        "intent": {},
        "planner": {},
        "mapper": {},
        "sources": {},
        "extraction": {},
        "fact_check": {},
        "extracted_claims": {},
        "claims": {},
        "evidence": {},
        "clustered_evidence": {},
        "evidence_graph": {},
        "consensus": {},
        "analysis": {},
        "session_metrics": {},
        "report": "",
        "progress": [],
        "logs": [],
        "event_queue": event_queue if event_queue is not None else asyncio.Queue(),
        "last_event_time": time.time(),
        "health": {"completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []},
    }

    final_state = await compiled.ainvoke(initial_state)
    final_metrics = compute_canonical_metrics(final_state)
    final_state["session_metrics"] = final_metrics

    # Persist final checkpoint cleanly (excluding asyncio.Queue)
    try:
        checkpoint_payload = {k: v for k, v in final_state.items() if k != "event_queue"}
        session_manager.save_checkpoint(session_id, checkpoint_payload, "completed")
    except Exception as exc:
        logger.warning(f"Failed to persist final checkpoint for {session_id}: {exc}")

    return final_state
