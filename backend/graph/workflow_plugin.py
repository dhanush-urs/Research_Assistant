"""
Plugin-based workflow for Research OS.

This workflow integrates with the AgentRegistry and migrated agent plugins,
allowing the existing pipeline to continue to function while using the new plugin-based architecture.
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

from core.agent_registry import AgentRegistry
from core.agent_plugin import AgentInput, AgentOutput, PluginConfig
from core.plugin import PluginStatus
from core.event_bus import EventBus, Event

# Initialize the agent registry
event_bus = EventBus()
agent_registry = AgentRegistry(event_bus)

# Register the migrated agent plugins
async def register_agents():
    """Register all migrated agents with the agent registry"""
    # Register Planner Agent
    planner_config = PluginConfig(
        plugin_id="planner",
        plugin_type="agent",
        enabled=True
    )
    from agents.planner_plugin import PlannerAgent
    planner_agent = PlannerAgent(planner_config)
    await agent_registry.register_agent(planner_agent)
    
    # Register Intent Resolver Agent
    intent_config = PluginConfig(
        plugin_id="intent_resolver",
        plugin_type="agent",
        enabled=True
    )
    from agents.intent_resolver_plugin import IntentResolverAgent
    intent_agent = IntentResolverAgent(intent_config)
    await agent_registry.register_agent(intent_agent)
    
    # Register Mapper Agent
    mapper_config = PluginConfig(
        plugin_id="mapper",
        plugin_type="agent",
        enabled=True
    )
    from agents.mapper_plugin import MapperAgent
    mapper_agent = MapperAgent(mapper_config)
    await agent_registry.register_agent(mapper_agent)
    
    # Register Search Agent
    search_config = PluginConfig(
        plugin_id="search",
        plugin_type="agent",
        enabled=True
    )
    from agents.search_plugin import SearchAgent
    search_agent = SearchAgent(search_config)
    await agent_registry.register_agent(search_agent)
    
    # Register Extractor Agent
    extractor_config = PluginConfig(
        plugin_id="extractor",
        plugin_type="agent",
        enabled=True
    )
    from agents.extractor_plugin import ExtractorAgent
    extractor_agent = ExtractorAgent(extractor_config)
    await agent_registry.register_agent(extractor_agent)
    
    # Register Fact Checker Agent
    fact_checker_config = PluginConfig(
        plugin_id="fact_checker",
        plugin_type="agent",
        enabled=True
    )
    from agents.fact_checker_plugin import FactCheckerAgent
    fact_checker_agent = FactCheckerAgent(fact_checker_config)
    await agent_registry.register_agent(fact_checker_agent)
    
    # Register Claim Extractor Agent
    claim_extractor_config = PluginConfig(
        plugin_id="claim_extractor",
        plugin_type="agent",
        enabled=True
    )
    from agents.claim_extractor_plugin import ClaimExtractorAgent
    claim_extractor_agent = ClaimExtractorAgent(claim_extractor_config)
    await agent_registry.register_agent(claim_extractor_agent)
    
    # Register Claim Verifier Agent
    claim_verifier_config = PluginConfig(
        plugin_id="claim_verifier",
        plugin_type="agent",
        enabled=True
    )
    from agents.claim_verifier_plugin import ClaimVerifierAgent
    claim_verifier_agent = ClaimVerifierAgent(claim_verifier_config)
    await agent_registry.register_agent(claim_verifier_agent)
    
    # Register Evidence Graph Agent
    evidence_graph_config = PluginConfig(
        plugin_id="evidence_graph",
        plugin_type="agent",
        enabled=True
    )
    from agents.evidence_graph_plugin import EvidenceGraphAgent
    evidence_graph_agent = EvidenceGraphAgent(evidence_graph_config)
    await agent_registry.register_agent(evidence_graph_agent)
    
    # Register Analyst Agent
    analyst_config = PluginConfig(
        plugin_id="analyst",
        plugin_type="agent",
        enabled=True
    )
    from agents.analyst_plugin import AnalystAgent
    analyst_agent = AnalystAgent(analyst_config)
    await agent_registry.register_agent(analyst_agent)
    
    # Register Writer Agent
    writer_config = PluginConfig(
        plugin_id="writer",
        plugin_type="agent",
        enabled=True
    )
    from agents.writer_plugin import WriterAgent
    writer_agent = WriterAgent(writer_config)
    await agent_registry.register_agent(writer_agent)

# ---------------------------------------------------------------------------
# Per-agent timeout budgets (seconds)
# ---------------------------------------------------------------------------
TIMEOUTS = {
    "planner":          120,
    "intent_resolver": 120,
    "mapper":           120,
    "search":           120,
    "extractor":       600,
    "fact_checker":    300,
    "claim_extractor": 600,
    "claim_verifier": 600,
    "evidence_graph": 300,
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

class AgentFailureError(Exception):
    """Raised when an agent exhausts all retries and no safe fallback exists."""
    def __init__(self, agent: str, error_type: str, reason: str, correlation_id: str):
        super().__init__(f"Agent {agent} failed: {reason}")
        self.agent = agent
        self.error_type = error_type
        self.reason = reason
        self.correlation_id = correlation_id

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
    coro_factory,                # Callable[], Awaitable]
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
                delay = 0.1          # FAST RETRY FOR TESTS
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
            
            if fallback_result is not None:
                return fallback_result
                
            raise AgentFailureError(
                agent=agent,
                error_type=type(exc).__name__,
                reason=friendly,
                correlation_id=state.get("session_id", "unknown")
            ) from exc
            
    if fallback_result is not None:
        return fallback_result
        
    raise AgentFailureError(
        agent=agent,
        error_type=type(last_exc).__name__ if last_exc else "Unknown",
        reason="Unknown error exhausted retries",
        correlation_id=state.get("session_id", "unknown")
    ) from last_exc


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
                    
                    raise e
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

@safe_node("planner", "planner", lambda s: None)
async def planner_node(state: ResearchState) -> dict:
    _trace_log(state, "planner", "before")
    t0 = time.time()
    emit_event(state, "planner", "log", "PLANNER_STARTED", type_="log")
    emit_event(state, "planner", "running", "Planning research strategy...")

    async def _invoke():
        input_data = AgentInput(query=state["query"])
        result = await agent_registry.execute_agent("planner", input_data)
        return result

    result = await _run_agent(
        state, "planner",
        _invoke,
        fallback_result=None,
        max_retries=2,
    )

    planner_dict = result.result if result and isinstance(result.result, dict) else {}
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

    fallback_intent = IntentOutput(
        user_query=state["query"],
        resolved_topic=state["query"],
        domain="general",
        aliases=[],
        scale="medium",
    )

    async def _invoke():
        input_data = AgentInput(query=state["query"])
        result = await agent_registry.execute_agent("intent_resolver", input_data)
        return result

    result = await _run_agent(
        state, "intent_resolver",
        _invoke,
        fallback_result=fallback_intent,
        max_retries=1,
    )

    if hasattr(result, "result") and result and isinstance(result.result, dict):
        intent_dict = result.result
    else:
        if hasattr(result, "model_dump"):
            intent_dict = result.model_dump()
        else:
            intent_dict = fallback_intent.model_dump()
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

    query = state.get("intent", {}).get("resolved_topic") or state["query"]
    fallback_mapper = MapperOutput(topic=query, subtopics=[query])

    async def _invoke():
        input_data = AgentInput(query=query, context={"intent": state.get("intent")})
        result = await agent_registry.execute_agent("mapper", input_data)
        return result

    result = await _run_agent(
        state, "mapper",
        _invoke,
        fallback_result=fallback_mapper,
        max_retries=1,
    )

    mapper_dict = result.result if result and isinstance(result.result, dict) else fallback_mapper.model_dump()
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

    fallback_search = SearchOutput(sources=[], filtered_count=0, duration=0)

    async def _invoke():
        input_data = AgentInput(query=state["query"], context={"mapper": state.get("mapper"), "planner": state.get("planner")})
        result = await agent_registry.execute_agent("search", input_data)
        return result

    result = await _run_agent(
        state, "search",
        _invoke,
        fallback_result=fallback_search,
        max_retries=1,
    )

    sources_dict = result.result if result and isinstance(result.result, dict) else fallback_search.model_dump()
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

    fallback_ext = ExtractorOutput(documents=[], total_attempted=0, total_successful=0,
                                   total_words_extracted=0, duration=0)

    # FIX BUG 1 (ROOT CAUSE): state["sources"] is the full SearchOutput dict
    # {"sources": [...], "filtered_count": ..., "duration": ...}.
    # The ExtractorAgent.execute() does context.get("sources", []) and expects a list.
    # Passing the wrapper dict caused iteration over dict keys, not Source objects.
    # Extract the actual source list before passing to extractor.
    sources_list = state.get("sources", {}).get("sources", [])
    print(f"\n[EXTRACTOR_DEBUG] Passing {len(sources_list)} sources to extractor")

    async def _invoke():
        input_data = AgentInput(query=state["query"], context={"sources": sources_list})
        result = await agent_registry.execute_agent("extractor", input_data)
        return result

    result = await _run_agent(
        state, "extractor",
        _invoke,
        fallback_result=fallback_ext,
        max_retries=1,
    )

    ext_dict = result.result if result and isinstance(result.result, dict) else fallback_ext.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "documents.json", ext_dict)

    words = ext_dict.get("total_words_extracted", 0)
    successful = ext_dict.get("total_successful", 0)

    if words < 500:
        msg = f"Low evidence warning: only {words} words extracted from {successful} sources. Continuing with available data."
        emit_event(state, "extractor", "warning", msg, type_="progress")

    else:
        emit_event(state, "extractor",
                   "complete",
                   f"Extracted {words:,} words from {successful} sources",
                   metrics={"words_extracted": words, "sources_extracted": successful, "duration": ext_dict.get("duration", 0)})

    _trace_log(state, "extractor", "after")
    return {"extraction": ext_dict}


@safe_node("fact_checker", "fact_check", lambda s: FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0).model_dump())
async def fact_checker_node(state: ResearchState) -> dict:
    _trace_log(state, "fact_checker", "before")
    t0 = time.time()
    emit_event(state, "fact_checker", "running", "Classifying and deduplicating sources...")

    ext_dict = state.get("extraction", {})
    fallback_fc = FactCheckOutput(
        documents=ext_dict.get("documents", []), conflicts=[], duplicates_removed=0, average_quality_score=0.0
    )

    async def _invoke():
        # FIX BUG 2: fact_checker plugin's execute() reads context["extractor"], not "extraction".
        input_data = AgentInput(query=state["query"], context={
            "extractor": state.get("extraction"),
            "planner": state.get("planner")
        })
        result = await agent_registry.execute_agent("fact_checker", input_data)
        return result

    result = await _run_agent(
        state, "fact_checker",
        _invoke,
        fallback_result=fallback_fc,
        max_retries=1,
    )

    # CRITICAL FIX: _run_agent may return fallback_fc (a FactCheckOutput object, not AgentOutput)
    # when all attempts fail. Accessing result.result on a FactCheckOutput raises AttributeError.
    # Use hasattr guard to safely fall back to fallback_fc.model_dump().
    if hasattr(result, "result") and result and isinstance(result.result, dict):
        fact_dict = result.result
    else:
        # _run_agent returned the fallback domain object directly
        if hasattr(result, "model_dump"):
            fact_dict = result.model_dump()
        else:
            fact_dict = fallback_fc.model_dump()

    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "fact_check_results.json", fact_dict)

    # Boundary diagnostic log
    _passed = len([d for d in fact_dict.get("documents", []) if d.get("status") == "passed"])
    _total = len(fact_dict.get("documents", []))
    print(f"[FACT_CHECKER] output: {_passed}/{_total} docs passed, avg_quality={fact_dict.get('average_quality_score', 0):.1f}")
    emit_event(state, "fact_checker", "complete",
               f"{_passed} sources accepted, avg quality: {int(fact_dict.get('average_quality_score', 0))}",
               metrics={"sources_filtered": _total - _passed, "duration": int(time.time() - t0)})
    _trace_log(state, "fact_checker", "after")
    return {"fact_check": fact_dict}


@safe_node("claim_extractor", "extracted_claims", lambda s: ClaimExtractionOutput(claims=[], total_extracted=0, duration=0).model_dump())
async def claim_extractor_node(state: ResearchState) -> dict:
    _trace_log(state, "claim_extractor", "before")
    emit_event(state, "claim_extractor", "running", "Extracting claims...")

    # PHASE 1: Capture exact state before Claim Extractor
    fc_out = state.get("fact_check")
    print(f"[DEBUG workflow] ===== CLAIM EXTRACTOR INPUT =====")
    print(f"[DEBUG workflow] fact_check type: {type(fc_out)}")
    if isinstance(fc_out, dict):
        print(f"[DEBUG workflow] fact_check keys: {list(fc_out.keys())}")
        docs = fc_out.get('documents', [])
        print(f"[DEBUG workflow] documents count: {len(docs)}")
        for i, d in enumerate(docs[:5]):
            print(f"  doc {i}: url={d.get('url','')[:50]} status={d.get('status')} quality={d.get('quality_score')} content_len={len(d.get('content',''))}")
    else:
        print(f"[DEBUG workflow] fact_check is not dict: {fc_out}")

    fallback_ce = ClaimExtractionOutput(claims=[], total_extracted=0, duration=0)

    async def _invoke():
        # FIX BUG 3: claim_extractor plugin's execute() reads context["fact_checker"], not "fact_check".
        input_data = AgentInput(query=state["query"], context={"fact_checker": state.get("fact_check")})
        
        # PHASE 3: Add boundary validation
        fc_check = input_data.context.get("fact_checker")
        print(f"[DEBUG workflow] AgentInput context fact_checker type: {type(fc_check)}")
        if isinstance(fc_check, dict):
            print(f"[DEBUG workflow] AgentInput context doc count: {len(fc_check.get('documents', []))}")
        
        result = await agent_registry.execute_agent("claim_extractor", input_data)
        return result

    result = await _run_agent(
        state, "claim_extractor",
        _invoke,
        fallback_result=fallback_ce,
        max_retries=1,
    )

    # CRITICAL FIX: same _run_agent fallback type guard as fact_checker_node
    if hasattr(result, "result") and result and isinstance(result.result, dict):
        claims_dict = result.result
    else:
        if hasattr(result, "model_dump"):
            claims_dict = result.model_dump()
        else:
            claims_dict = fallback_ce.model_dump()

    n = claims_dict.get("total_extracted", 0)
    print(f"[CLAIM_EXTRACTOR] output: {n} claims extracted")

    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "extracted_claims.json", claims_dict)

    if n < 5:
        msg = f"Only {n} claims extracted. Evidence base is thin; report quality may be limited."
        emit_event(state, "claim_extractor", "warning", msg, type_="progress")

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

    async def _invoke():
        # FIX BUG 4: claim_verifier plugin's execute() reads context["fact_checker"] and
        # context["claim_extractor"], not "fact_check" / "extracted_claims".
        input_data = AgentInput(query=state["query"], context={
            "fact_checker": state.get("fact_check"),
            "claim_extractor": state.get("extracted_claims")
        })
        result = await agent_registry.execute_agent("claim_verifier", input_data)
        return result

    result = await _run_agent(
        state, "claim_verifier",
        _invoke,
        fallback_result=fallback_cv,
        max_retries=1,
    )

    # CRITICAL FIX: same _run_agent fallback type guard
    if hasattr(result, "result") and result and isinstance(result.result, dict):
        cv_dict = result.result
    else:
        if hasattr(result, "model_dump"):
            cv_dict = result.model_dump()
        else:
            cv_dict = fallback_cv.model_dump()

    n = len(cv_dict.get("verified_claims", []))
    print(f"[CLAIM_VERIFIER] output: {n} verified claims")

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
        "source_nodes": [], "claim_nodes": [], "entity_nodes": [], "topic_nodes": [], "edges": []
    }

    graph_dict = empty_graph  # safe default
    try:
        async def _invoke():
            input_data = AgentInput(query=state["query"], context={"fact_checker": state.get("fact_check"), "claim_verifier": state.get("claims")})
            result = await agent_registry.execute_agent("evidence_graph", input_data)
            return result

        result = await asyncio.wait_for(
            _invoke(),
            timeout=TIMEOUTS["evidence_graph"],
        )
        # FIX BUG 5: result is an AgentOutput, not a raw dict. Access .result.
        # Previously graph_dict = result.model_dump() serialized the AgentOutput wrapper,
        # and then was unconditionally overwritten by graph_dict = empty_graph outside the try.
        if hasattr(result, "result") and result and isinstance(result.result, dict):
            graph_dict = result.result
        
        # Check if the agent returned a fallback (error handled internally)
        if hasattr(result, "metadata") and result.metadata.get("fallback"):
            print(f"EVIDENCE GRAPH FALLBACK DETECTED: {result.metadata.get('error', 'Unknown error')}")
            friendly = _friendly_error("evidence_graph", Exception(result.metadata.get('error', 'Agent fallback')))
            emit_event(state, "evidence_graph", "warning",
                       f"Evidence Graph skipped: {friendly}", type_="log")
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
            
            graph_dict = {
                "source_nodes": fallback_sources,
                "claim_nodes": fallback_claims,
                "entity_nodes": [],
                "topic_nodes": [{"id": "topic_0", "name": "Uncategorized Claims"}],
                "edges": [] 
            }
    except Exception as exc:
        print(f"EVIDENCE GRAPH ERROR CAUGHT in plugin: {exc}")
        friendly = _friendly_error("evidence_graph", exc)
        emit_event(state, "evidence_graph", "warning",
                   f"Evidence Graph skipped: {friendly}", type_="log")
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
        
        graph_dict = {
            "source_nodes": fallback_sources,
            "claim_nodes": fallback_claims,
            "entity_nodes": [],
            "topic_nodes": [{"id": "topic_0", "name": "Uncategorized Claims"}],
            "edges": [] 
        }

    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "evidence_graph.json", graph_dict)
    
    # Persist graph to SQLite database
    try:
        await init_db()
        async with async_session() as db:
            from db.models import SourceModel, ClaimModel, EdgeModel
            from sqlalchemy.dialects.sqlite import insert as sqlite_insert
            
            for src in graph_dict.get("source_nodes", []):
                stmt = sqlite_insert(SourceModel).values(
                    id=src["id"],
                    url=src["url"],
                    domain=src["domain"],
                    title=src["title"],
                    source_type=src["source_type"],
                    quality_score=src["quality_score"],
                    credibility_score=src.get("credibility_score", 0.0)
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=['url'],
                    set_=dict(
                        id=src["id"],
                        domain=src["domain"],
                        title=src["title"],
                        source_type=src["source_type"],
                        quality_score=src["quality_score"],
                        credibility_score=getattr(src, "credibility_score", 0.0)
                    )
                )
                await db.execute(stmt)
            
            for claim in graph_dict.get("claim_nodes", []):
                stmt = sqlite_insert(ClaimModel).values(
                    id=claim["id"],
                    source_id=claim.get("source_id", None),
                    atomic_statement=claim.get("text", ""),
                    exact_quote=claim.get("exact_quote", "")
                )
                await db.execute(stmt)
            
            for edge in graph_dict.get("edges", []):
                stmt = sqlite_insert(EdgeModel).values(
                    id=f"{edge['source_id']}_{edge['target_id']}_{edge.get('relationship', 'RELATES')}",
                    source_id=edge["source_id"],
                    target_id=edge["target_id"],
                    relationship_type=edge["relationship"],
                    confidence=edge.get("weight", 1.0)
                )
                await db.execute(stmt)
    except Exception as exc:
        emit_event(state, "evidence_graph", "error", f"Database persistence failed: {str(exc)}", type_="log")

    emit_event(state, "evidence_graph", "complete",
               f"Graph completed with {len(graph_dict.get('topic_nodes', []))} clusters",
               metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "evidence_graph", "after")
    return {"evidence_graph": graph_dict}


@safe_node("consensus", "consensus", lambda s: {"consensus_findings": [], "emerging_findings": [], "disputed_findings": [], "total_findings": 0})
async def consensus_node(state: ResearchState) -> dict:
    _trace_log(state, "consensus", "before")
    t0 = time.time()
    emit_event(state, "consensus", "running", "Synthesizing consensus and analyzing findings...")
    
    from agents.consensus_engine import run_consensus_engine
    from models.schemas import EvidenceGraphOutput
    
    empty_consensus = {"consensus_findings": [], "emerging_findings": [], "disputed_findings": [], "total_findings": 0}
    graph_out = state.get("evidence_graph", {})
    if not isinstance(graph_out, dict):
        graph_out = getattr(graph_out, "model_dump", lambda: empty_consensus)()

    try:
        # We must convert dict to EvidenceGraphOutput for the engine
        eg_out = EvidenceGraphOutput(**graph_out)
        consensus_out = await run_consensus_engine(eg_out)
        consensus_dict = consensus_out.model_dump()
    except Exception as exc:
        emit_event(state, "consensus", "error", f"Consensus engine failed: {str(exc)}", type_="log")
        consensus_dict = empty_consensus

    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "consensus.json", consensus_dict)

    emit_event(state, "consensus", "complete",
               f"Consensus generated with {consensus_dict.get('total_findings', 0)} findings",
               metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "consensus", "after")
    return {"consensus": consensus_dict}


@safe_node("analyst", "analysis", lambda s: AnalystOutput(consensus_findings=[], conflicting_findings=[], emerging_trends=[], research_gaps=[], unique_insights=[], future_predictions=[], high_confidence_conclusions=[], average_confidence=0.0, is_partial=True).model_dump())
async def analyst_node(state: ResearchState) -> dict:
    _trace_log(state, "analyst", "before")
    t0 = time.time()
    emit_event(state, "analyst", "running", "Performing meta-analysis...")

    fallback_analyst = AnalystOutput(
        consensus_findings=[],
        conflicting_findings=[],
        emerging_trends=[],
        research_gaps=[],
        unique_insights=[],
        future_predictions=[],
        high_confidence_conclusions=[],
        average_confidence=0.0,
        is_partial=True
    )

    async def _invoke():
        input_data = AgentInput(query=state["query"], context={"consensus": state.get("consensus")})
        result = await agent_registry.execute_agent("analyst", input_data)
        return result

    result = await _run_agent(
        state, "analyst",
        _invoke,
        fallback_result=fallback_analyst,
        max_retries=1,
    )

    analysis_dict = result.result if result and isinstance(result.result, dict) else fallback_analyst.model_dump()
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "analyst.json", analysis_dict)

    emit_event(state, "analyst", "complete",
               f"Analysis completed",
               metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "analyst", "after")
    return {"analysis": analysis_dict}


@safe_node("writer", "report", lambda s: str)
async def writer_node(state: ResearchState) -> dict:
    _trace_log(state, "writer", "before")
    t0 = time.time()
    emit_event(state, "writer", "running", "Generating research report...")

    fallback_report = "# Research Report: Error\n\n> Failed to generate report due to system error."

    async def _invoke():
        input_data = AgentInput(query=state["query"], context={
            "planner": state.get("planner"),
            "search": state.get("sources"),
            "fact_checker": state.get("fact_check"),
            "analyst": state.get("analysis"),
            "consensus": state.get("consensus"),
            "evidence_graph": state.get("evidence_graph")
        })
        result = await agent_registry.execute_agent("writer", input_data)
        return result

    result = await _run_agent(
        state, "writer",
        _invoke,
        fallback_result=fallback_report,
        max_retries=1,
    )

    # result could be a string if fallback_result was returned directly
    if isinstance(result, str):
        report = result
    elif hasattr(result, "result") and result and isinstance(result.result, dict):
        report = result.result.get("report", fallback_report)
    elif hasattr(result, "result") and result and isinstance(result.result, str):
        report = result.result
    else:
        report = fallback_report
    run_dir = Path("data/research_runs") / state["session_id"]
    _save(run_dir, "report.md", {"report": report})

    emit_event(state, "writer", "complete",
               "Research report generated",
               metrics={"duration": int(time.time() - t0)})
    _trace_log(state, "writer", "after")
    return {"report": report}


# ---------------------------------------------------------------------------
# Workflow Graph
# ---------------------------------------------------------------------------


async def run_workflow(session_id: str, query: str, emit_cb, event_queue: asyncio.Queue = None) -> dict:
    """Execute the research workflow using the plugin-based architecture"""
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
    workflow.add_node("writer", writer_node)
    
    workflow.add_edge(START, "planner")
    workflow.add_edge("planner", "intent_resolver")
    workflow.add_edge("intent_resolver", "mapper")
    workflow.add_edge("mapper", "search")
    workflow.add_edge("search", "extractor")
    workflow.add_edge("extractor", "fact_checker")
    def check_sources(state: ResearchState) -> str:
        fact_dict = state.get("fact_check", {})
        passed = len([d for d in fact_dict.get("documents", []) if isinstance(d, dict) and d.get("status") == "passed"])
        if passed == 0:
            return "writer"
        return "claim_extractor"
        
    workflow.add_conditional_edges("fact_checker", check_sources)
    workflow.add_edge("claim_extractor", "claim_verifier")
    workflow.add_edge("claim_verifier", "evidence_graph")
    workflow.add_edge("evidence_graph", "consensus")
    workflow.add_edge("consensus", "analyst")
    workflow.add_edge("analyst", "writer")
    workflow.add_edge("writer", END)
    
    workflow = workflow.compile()
    
    initial_state = {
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
        "evidence_graph": {},
        "consensus": {},
        "analysis": {},
        "session_metrics": {},
        "report": "",
        "progress": [],
        "logs": [],
        "event_queue": event_queue if event_queue is not None else asyncio.Queue(),
        "health": {"completed": [], "failed": [], "warnings": [], "retries": {}}
    }
    
    final_state = await workflow.ainvoke(initial_state)
    
    return final_state
