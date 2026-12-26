"""
FastAPI routes for Research OS.

Features:
- /api/health, /api/ready, /api/providers (sanitized operational observability)
- /api/research/stream (SSE with independent 15s heartbeat, event_id, terminal monotonicity)
- /api/research/{session_id}/events (SSE reconnect/resume replay from persisted/in-memory event log)
- /api/research/{session_id}/cancel (explicit USER_CANCELLED signaling)
- /api/sessions CRUD + search + rename + export (md|json|csv|bibtex|pdf|docx) + import
- /api/sessions/{session_id}/chat (evidence-grounded follow-up Q&A)
- /api/sessions/{session_id}/hypotheses (proposed hypotheses & experiment plans)
- /api/memory/search (cross-session SQLite research memory)
"""

import asyncio
import json
import logging
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sse_starlette.sse import EventSourceResponse

from config import settings
from db.database import async_session, init_db
from db.models import MemoryChunkModel, SessionModel
from graph.workflow_plugin import compute_canonical_metrics, run_workflow
from models.schemas import ResearchRequest, SessionRecord
from routing.model_router import model_router
from services.export_service import (
    export_bibtex,
    export_csv,
    export_docx,
    export_json,
    export_markdown,
    export_pdf,
)
from services.memory_service import search_memory, store_session_memory
from services.research_tools import answer_followup_question, generate_hypotheses_and_experiments
from utils.security import redact_secrets, safe_resolve_child_path, sanitize_session_id
from utils.session_manager import session_manager

logger = logging.getLogger(__name__)
router = APIRouter()


class APIError(Exception):
    """Custom API error with standardized JSON format."""

    def __init__(self, message: str, status_code: int = 500, details: dict = None):
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        super().__init__(self.message)


class RenameSessionRequest(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    project_id: Optional[str] = Field(None, max_length=100)


class FollowUpRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)


class ImportSessionRequest(BaseModel):
    id: Optional[str] = None
    query: str = Field(..., min_length=3, max_length=10000)
    title: Optional[str] = None
    report: str = ""
    metadata: dict = Field(default_factory=dict)


TERMINAL_STATES = {"COMPLETED", "FAILED", "CANCELLED"}
TERMINAL_REASONS = {
    "USER_CANCELLED": "User clicked stop",
    "CLIENT_DISCONNECTED": "Browser closed or navigated away",
    "HEARTBEAT_TIMEOUT": "No frontend heartbeat received",
    "PROVIDER_TIMEOUT": "LLM provider exceeded timeout",
    "PROVIDER_RATE_LIMITED": "Provider rate limit (429) after retries",
    "PROVIDER_UNAVAILABLE": "Provider unavailable (503) after fallbacks",
    "WORKFLOW_FAILED": "Unexpected exception during workflow",
    "COMPLETED": "Normal completion",
}

# In-memory active run registry for explicit cancel & event replay
_ACTIVE_RUNS: Dict[str, Dict[str, Any]] = {}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _atomic_save_json_sessions(sessions: List[SessionRecord]):
    path = Path(settings.storage_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump([s.model_dump() for s in sessions], f, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_sessions() -> list[SessionRecord]:
    """Load sessions from JSON storage safely (preserves all legacy sessions)."""
    if not os.path.exists(settings.storage_path):
        return []
    try:
        with open(settings.storage_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        out = []
        for item in data:
            try:
                out.append(SessionRecord(**item))
            except Exception:
                continue
        return out
    except Exception as exc:
        logger.error(f"Failed to load sessions: {exc}")
        return []


def save_sessions(sessions: list[SessionRecord]):
    try:
        _atomic_save_json_sessions(sessions)
    except Exception as exc:
        logger.error(f"Failed to save sessions: {exc}")
        raise APIError("Failed to save sessions", status_code=500, details={"error": str(exc)})


async def _upsert_session_db(record: SessionRecord, status: str = "COMPLETED", metrics: Optional[dict] = None, state: Optional[dict] = None):
    try:
        await init_db()
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        now = _utc_now()
        meta = record.metadata or {}
        stmt = sqlite_insert(SessionModel).values(
            id=record.id,
            query=record.query,
            title=record.title or record.query[:80],
            status=status,
            created_at=record.created_at,
            updated_at=now,
            report=record.report,
            metrics_json=json.dumps(metrics or {}),
            state_json=json.dumps(state or {}, default=str) if state else None,
            project_id=meta.get("project_id"),
        ).on_conflict_do_update(
            index_elements=["id"],
            set_=dict(
                title=record.title or record.query[:80],
                status=status,
                updated_at=now,
                report=record.report,
                metrics_json=json.dumps(metrics or {}),
                state_json=json.dumps(state or {}, default=str) if state else None,
                project_id=meta.get("project_id"),
            ),
        )
        async with async_session() as db:
            await db.execute(stmt)
            await db.commit()
    except Exception as exc:
        logger.warning(f"SQLite session upsert warning: {exc}")


def _load_session_artifacts(session_id: str) -> Dict[str, Any]:
    """Load persisted run JSON artifacts for a session if present on disk."""
    try:
        base = Path(settings.data_dir) / "research_runs"
        run_dir = safe_resolve_child_path(base, session_id)
    except ValueError:
        return {}
    if not run_dir.exists():
        return {}
    file_map = {
        "planner": "planner.json",
        "intent": "intent.json",
        "mapper": "mapper.json",
        "sources": "sources.json",
        "extraction": "documents.json",
        "fact_check": "fact_check_results.json",
        "extracted_claims": "extracted_claims.json",
        "claims": "verified_claims.json",
        "evidence_graph": "evidence_graph.json",
        "consensus": "consensus.json",
        "analysis": "analyst.json",
        "metrics": "validation_metrics.json",
    }
    artifacts: Dict[str, Any] = {}
    for key, fname in file_map.items():
        p = run_dir / fname
        if p.exists():
            try:
                artifacts[key] = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
    return artifacts


def _record_event(run_info: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
    run_info["seq"] += 1
    enriched = {"event_id": run_info["seq"], **event}
    run_info["events"].append(enriched)
    # Keep bounded replay buffer
    if len(run_info["events"]) > 1000:
        run_info["events"] = run_info["events"][-1000:]
    # Enforce terminal-state monotonicity
    if enriched.get("type") == "state":
        new_status = enriched.get("status")
        if run_info["status"] not in TERMINAL_STATES:
            run_info["status"] = new_status
        elif new_status not in TERMINAL_STATES:
            # Never revert from terminal state back to RUNNING!
            return enriched
    return enriched


# ---------------------------------------------------------------------------
# Observability & Provider Health Endpoints
# ---------------------------------------------------------------------------

@router.get("/api/health")
async def health_check():
    """Liveness check exposing sanitized operational state (never secrets)."""
    snapshot = model_router.get_health_snapshot()
    return {
        "status": "ok",
        "timestamp": _utc_now(),
        "providers_registered": list(snapshot.keys()),
        "active_runs": len([r for r in _ACTIVE_RUNS.values() if r["status"] not in TERMINAL_STATES]),
    }


@router.get("/api/ready")
async def readiness_check():
    """Readiness check verifying DB initialization and at least one registered LLM provider."""
    db_ok = False
    try:
        await init_db()
        db_ok = True
    except Exception as exc:
        logger.error(f"Readiness DB check failed: {exc}")
    snapshot = model_router.get_health_snapshot()
    providers_ready = len(snapshot) > 0
    ready = db_ok and providers_ready
    status_code = 200 if ready else 503
    return Response(
        content=json.dumps({
            "ready": ready,
            "database": "ok" if db_ok else "error",
            "llm_providers_count": len(snapshot),
            "timestamp": _utc_now(),
        }),
        status_code=status_code,
        media_type="application/json",
    )


@router.get("/api/providers")
async def provider_status():
    """Sanitized provider health, circuit states, and token telemetry (no API keys)."""
    snapshot = model_router.get_health_snapshot()
    healthy = any(p["circuit_state"] == "closed" for p in snapshot.values()) if snapshot else False
    return {
        "overall": "healthy" if healthy else ("degraded" if snapshot else "unconfigured"),
        "providers": snapshot,
        "tavily_configured": bool(settings.tavily_api_key and "dummy" not in settings.tavily_api_key.lower()),
        "academic_search_enabled": bool(settings.enable_academic_search),
        "timestamp": _utc_now(),
    }


# ---------------------------------------------------------------------------
# SSE Research Streaming & Cancellation & Reconnect
# ---------------------------------------------------------------------------

@router.post("/api/research/stream")
async def stream_research(request: ResearchRequest, req: Request):
    query = request.query.strip()
    if len(query) > 2000:
        query = query[:2000].rstrip()

    event_queue: asyncio.Queue = asyncio.Queue()
    session_id = str(uuid.uuid4())
    run_started_at = _utc_now()

    run_info: Dict[str, Any] = {
        "session_id": session_id,
        "query": query,
        "status": "INITIALIZING",
        "started_at": run_started_at,
        "seq": 0,
        "events": [],
        "cancellation_reason": None,
        "task": None,
    }
    _ACTIVE_RUNS[session_id] = run_info

    async def enqueue(event: Dict[str, Any]):
        enriched = _record_event(run_info, event)
        if enriched.get("type") == "state" and run_info["status"] in TERMINAL_STATES and enriched.get("status") not in TERMINAL_STATES:
            return
        await event_queue.put(enriched)

    async def run_workflow_task():
        await enqueue({"type": "state", "status": "INITIALIZING", "session_id": session_id, "timestamp": _utc_now()})
        await enqueue({"type": "log", "agent": "system", "status": "info", "message": "PIPELINE_CREATED", "session_id": session_id, "timestamp": _utc_now()})
        try:
            await enqueue({
                "type": "state",
                "status": "RUNNING",
                "session_id": session_id,
                "timestamp": run_started_at,
                "run_started_at": run_started_at,
            })
            await enqueue({
                "type": "progress",
                "agent": "planner",
                "status": "running",
                "message": "workflow_started",
                "session_id": session_id,
                "timestamp": run_started_at,
            })

            final_state = await run_workflow(session_id, query, None, event_queue)
            report_content = final_state.get("report", "")
            canonical_metrics = final_state.get("session_metrics") or compute_canonical_metrics(final_state)

            record = SessionRecord(
                id=session_id,
                query=query,
                title=query[:80],
                created_at=run_started_at,
                report=report_content,
                metadata={"metrics": canonical_metrics, "health": final_state.get("health", {})},
            )
            sessions = load_sessions()
            sessions.append(record)
            save_sessions(sessions)
            await _upsert_session_db(record, status="COMPLETED", metrics=canonical_metrics)

            try:
                await store_session_memory(session_id, final_state)
            except Exception as mem_exc:
                logger.warning(f"Memory store warning for {session_id}: {mem_exc}")

            await enqueue({
                "type": "report",
                "agent": "system",
                "status": "complete",
                "session_id": session_id,
                "message": report_content,
                "metrics": canonical_metrics,
                "health": final_state.get("health", {}),
                "fact_check_stats": final_state.get("fact_check", {}),
                "evidence_stats": final_state.get("evidence_graph", {}),
                "extraction_stats": final_state.get("extraction", {}),
                "sources_stats": final_state.get("sources", {}),
                "claim_stats": final_state.get("claims", {}),
                "analysis_stats": final_state.get("analysis", {}),
                "consensus_stats": final_state.get("consensus", {}),
                "timestamp": _utc_now(),
            })
            await enqueue({
                "type": "state",
                "status": "COMPLETED",
                "session_id": session_id,
                "timestamp": _utc_now(),
                "terminal_reason": "COMPLETED",
            })
            await event_queue.put(None)
        except asyncio.CancelledError:
            reason = run_info.get("cancellation_reason") or "CLIENT_DISCONNECTED"
            logger.info(f"Workflow cancelled for session {session_id}: {reason}")
            await enqueue({
                "type": "state",
                "status": "CANCELLED",
                "session_id": session_id,
                "timestamp": _utc_now(),
                "terminal_reason": reason,
            })
            await enqueue({
                "type": "log",
                "agent": "system",
                "status": "info",
                "message": f"WORKFLOW_CANCELLED: {TERMINAL_REASONS.get(reason, reason)}",
                "timestamp": _utc_now(),
            })
            await event_queue.put(None)
            raise
        except Exception as exc:
            err_msg = redact_secrets(str(exc)) or type(exc).__name__
            logger.error(f"Workflow failed for session {session_id}: {err_msg}")
            await enqueue({
                "type": "state",
                "status": "FAILED",
                "session_id": session_id,
                "timestamp": _utc_now(),
                "terminal_reason": "WORKFLOW_FAILED",
            })
            await enqueue({
                "type": "error",
                "agent": "system",
                "status": "error",
                "session_id": session_id,
                "message": err_msg,
                "timestamp": _utc_now(),
            })
            await event_queue.put(None)

    task = asyncio.create_task(run_workflow_task())
    run_info["task"] = task
    req.state._workflow_task = task

    async def _heartbeat_generator():
        """Independent 15-second heartbeat regardless of queue state."""
        while True:
            try:
                await asyncio.sleep(15)
                if run_info["status"] in TERMINAL_STATES:
                    break
                hb = _record_event(run_info, {
                    "type": "heartbeat",
                    "timestamp": _utc_now(),
                    "session_id": session_id,
                })
                await event_queue.put(hb)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Heartbeat error for {session_id}: {exc}")
                break

    async def event_generator():
        heartbeat_task = asyncio.create_task(_heartbeat_generator())
        try:
            # First frame immediately notifies frontend of session_id for cancel/resume
            yield {
                "id": "0",
                "data": json.dumps({
                    "type": "progress",
                    "agent": "planner",
                    "status": "running",
                    "session_id": session_id,
                    "message": "Initializing...",
                    "timestamp": _utc_now(),
                }),
            }
            while True:
                event = await event_queue.get()
                if event is None:
                    yield {
                        "id": str(run_info["seq"] + 1),
                        "data": json.dumps({
                            "type": "stream_end",
                            "session_id": session_id,
                            "timestamp": _utc_now(),
                        }),
                    }
                    break
                if "event_id" not in event:
                    event = _record_event(run_info, event)
                yield {"id": str(event.get("event_id", 0)), "data": json.dumps(event, default=str)}
        except asyncio.CancelledError:
            if not run_info.get("cancellation_reason"):
                run_info["cancellation_reason"] = "CLIENT_DISCONNECTED"
            if task and not task.done():
                task.cancel()
            logger.info(f"SSE disconnected for session {session_id} ({run_info['cancellation_reason']})")
        except Exception as exc:
            logger.error(f"SSE generator error for {session_id}: {exc}")
            yield {"data": json.dumps({"type": "error", "message": "Stream error", "timestamp": _utc_now()})}
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass

    return EventSourceResponse(
        event_generator(),
        headers={
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Session-ID": session_id,
        },
    )


@router.post("/api/research/{session_id}/cancel")
async def cancel_research(session_id: str):
    """Explicitly cancel an active research run (sets USER_CANCELLED reason)."""
    try:
        sid = sanitize_session_id(session_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid session ID")
    run_info = _ACTIVE_RUNS.get(sid)
    if not run_info:
        raise HTTPException(status_code=404, detail="Active session not found")
    run_info["cancellation_reason"] = "USER_CANCELLED"
    task = run_info.get("task")
    if task and not task.done():
        task.cancel()
    return {"session_id": sid, "status": "cancelling", "terminal_reason": "USER_CANCELLED"}


@router.get("/api/research/{session_id}/events")
async def resume_events(session_id: str, since: int = Query(0, ge=0)):
    """Replay events emitted after `since` event_id for SSE reconnect/resume."""
    try:
        sid = sanitize_session_id(session_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid session ID")
    run_info = _ACTIVE_RUNS.get(sid)
    if not run_info:
        raise HTTPException(status_code=404, detail="Active or recent event buffer not found")
    missed = [e for e in run_info["events"] if e.get("event_id", 0) > since]
    return {
        "session_id": sid,
        "status": run_info["status"],
        "events": missed,
        "latest_event_id": run_info["seq"],
    }


# ---------------------------------------------------------------------------
# Session Management, Export, Import, Chat, Hypotheses & Memory
# ---------------------------------------------------------------------------

def _find_session_or_404(session_id: str) -> SessionRecord:
    try:
        sid = sanitize_session_id(session_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid session ID")
    for s in load_sessions():
        if s.id == sid:
            return s
    raise HTTPException(status_code=404, detail="Session not found")


@router.get("/api/sessions")
async def get_sessions(
    q: Optional[str] = Query(None, max_length=200),
    project_id: Optional[str] = Query(None, max_length=100),
):
    """List research sessions with optional keyword search and project filter."""
    sessions = load_sessions()
    if q:
        needle = q.strip().lower()
        sessions = [
            s for s in sessions
            if needle in (s.query or "").lower()
            or needle in (s.title or "").lower()
            or needle in (s.report or "").lower()
        ]
    if project_id:
        sessions = [s for s in sessions if (s.metadata or {}).get("project_id") == project_id]
    # Return newest first
    sessions.sort(key=lambda s: s.created_at or "", reverse=True)
    return [s.model_dump() for s in sessions]


@router.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    rec = _find_session_or_404(session_id)
    payload = rec.model_dump()
    artifacts = _load_session_artifacts(rec.id)
    if artifacts:
        payload["artifacts"] = artifacts
    return payload


@router.patch("/api/sessions/{session_id}")
async def update_session(session_id: str, body: RenameSessionRequest):
    try:
        sid = sanitize_session_id(session_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid session ID")
    sessions = load_sessions()
    updated = None
    for s in sessions:
        if s.id == sid:
            if body.title is not None:
                s.title = body.title.strip()
            if body.project_id is not None:
                s.metadata = dict(s.metadata or {})
                s.metadata["project_id"] = body.project_id.strip() or None
            updated = s
            break
    if not updated:
        raise HTTPException(status_code=404, detail="Session not found")
    save_sessions(sessions)
    await _upsert_session_db(updated)
    return updated.model_dump()


@router.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str):
    try:
        sid = sanitize_session_id(session_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid session ID")
    sessions = load_sessions()
    new_sessions = [s for s in sessions if s.id != sid]
    if len(sessions) == len(new_sessions):
        raise HTTPException(status_code=404, detail="Session not found")
    save_sessions(new_sessions)
    session_manager.delete_session(sid)
    try:
        await init_db()
        async with async_session() as db:
            await db.execute(delete(SessionModel).where(SessionModel.id == sid))
            await db.execute(delete(MemoryChunkModel).where(MemoryChunkModel.session_id == sid))
            await db.commit()
    except Exception:
        pass
    return {"message": "Session deleted", "session_id": sid}


@router.post("/api/sessions/import")
async def import_session(body: ImportSessionRequest):
    sid = str(uuid.uuid4())
    if body.id:
        try:
            sid = sanitize_session_id(body.id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid session ID")
    rec = SessionRecord(
        id=sid,
        query=body.query.strip(),
        title=(body.title or body.query[:80]).strip(),
        report=body.report,
        metadata=body.metadata,
    )
    sessions = load_sessions()
    sessions = [s for s in sessions if s.id != sid]
    sessions.append(rec)
    save_sessions(sessions)
    await _upsert_session_db(rec)
    return rec.model_dump()


@router.get("/api/sessions/{session_id}/export")
async def export_session(
    session_id: str,
    format: str = Query("md", pattern="^(md|json|csv|bibtex|pdf|docx)$"),
):
    rec = _find_session_or_404(session_id)
    artifacts = _load_session_artifacts(rec.id)
    title = rec.title or rec.query[:80]

    if format == "md":
        data, mime, fname = export_markdown(rec.report)
    elif format == "json":
        data, mime, fname = export_json({**rec.model_dump(), "artifacts": artifacts})
    elif format == "csv":
        data, mime, fname = export_csv(artifacts)
    elif format == "bibtex":
        data, mime, fname = export_bibtex(artifacts)
    elif format == "docx":
        data, mime, fname = export_docx(rec.report, title=title)
    elif format == "pdf":
        data, mime, fname = export_pdf(rec.report, title=title)
    else:
        raise HTTPException(status_code=400, detail="Unsupported export format")

    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{rec.id[:8]}-{fname}"'},
    )


@router.post("/api/sessions/{session_id}/chat")
async def followup_chat(session_id: str, body: FollowUpRequest):
    rec = _find_session_or_404(session_id)
    artifacts = _load_session_artifacts(rec.id)
    try:
        result = await answer_followup_question(artifacts, rec.report, body.question)
        return {"session_id": rec.id, **result}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Follow-up chat unavailable: {redact_secrets(str(exc))[:160]}")


@router.post("/api/sessions/{session_id}/hypotheses")
async def session_hypotheses(session_id: str):
    rec = _find_session_or_404(session_id)
    artifacts = _load_session_artifacts(rec.id)
    try:
        result = await generate_hypotheses_and_experiments(artifacts, rec.report, rec.query)
        return {"session_id": rec.id, **result}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Hypothesis generation unavailable: {redact_secrets(str(exc))[:160]}")


@router.get("/api/memory/search")
async def memory_search_endpoint(
    q: str = Query(..., min_length=2, max_length=500),
    project_id: Optional[str] = Query(None, max_length=100),
    session_id: Optional[str] = Query(None, max_length=128),
    top_k: int = Query(8, ge=1, le=30),
):
    results = await search_memory(q, project_id=project_id, session_id=session_id, top_k=top_k)
    return {"query": q, "count": len(results), "results": results}
