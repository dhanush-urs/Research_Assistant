from fastapi import APIRouter, HTTPException, Request
from sse_starlette.sse import EventSourceResponse
from models.schemas import ResearchRequest, SessionRecord
from graph.workflow_plugin import run_workflow
import asyncio
import json
import os
from config import settings
import logging

logger = logging.getLogger(__name__)

router = APIRouter()

class APIError(Exception):
    """Custom API error with standardized format."""
    def __init__(self, message: str, status_code: int = 500, details: dict = None):
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        super().__init__(self.message)

# Terminal reason codes for explicit cancellation semantics
TERMINAL_REASONS = {
    "USER_CANCELLED": "User clicked stop",
    "CLIENT_DISCONNECTED": "Browser closed or navigated away",
    "HEARTBEAT_TIMEOUT": "No frontend heartbeat for 45 seconds",
    "PROVIDER_TIMEOUT": "LLM provider exceeded timeout",
    "PROVIDER_RATE_LIMITED": "Provider rate limit (429) after retries",
    "PROVIDER_UNAVAILABLE": "Provider unavailable (503) after fallbacks",
    "WORKFLOW_FAILED": "Unexpected exception during workflow",
    "COMPLETED": "Normal completion",
}

def load_sessions() -> list[SessionRecord]:
    """Load sessions from storage with error handling."""
    if not os.path.exists(settings.storage_path):
        return []
    try:
        with open(settings.storage_path, "r") as f:
            data = json.load(f)
            return [SessionRecord(**item) for item in data]
    except json.JSONDecodeError as e:
        logger.error(f"Failed to decode sessions JSON: {e}")
        return []
    except Exception as e:
        logger.error(f"Failed to load sessions: {e}")
        return []

def save_sessions(sessions: list[SessionRecord]):
    """Save sessions to storage with error handling."""
    try:
        os.makedirs(os.path.dirname(settings.storage_path), exist_ok=True)
        with open(settings.storage_path, "w") as f:
            json.dump([s.model_dump() for s in sessions], f, indent=2)
    except Exception as e:
        logger.error(f"Failed to save sessions: {e}")
        raise APIError("Failed to save sessions", status_code=500, details={"error": str(e)})

@router.post("/api/research/stream")
async def stream_research(request: ResearchRequest, req: Request):
    """Stream research results with SSE."""
    try:
        # Truncate extremely long queries to keep LLM prompts manageable
        query = request.query.strip()
        if len(query) > 2000:
            query = query[:2000].rstrip()
        print(f"Backend API: Received /api/research/stream request for query: {query[:120]}{'...' if len(query) > 120 else ''}")
        event_queue = asyncio.Queue()
        import uuid
        session_id = str(uuid.uuid4())
        
        # Track cancellation reason for explicit terminal semantics
        cancellation_reason = {"reason": None}
        
        async def run_workflow_task():
            print(f"Backend API: run_workflow task started for session {session_id}")
            await event_queue.put({"type": "state", "status": "INITIALIZING", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "PIPELINE_CREATED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "PIPELINE_PERSISTED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "JOB_ENQUEUED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "WORKER_PICKED_UP_JOB", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            
            try:
                # Capture authoritative run start time BEFORE workflow execution
                # Use timezone-aware UTC and format with 'Z' suffix for explicit UTC in JavaScript
                run_started_at = __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat().replace('+00:00', 'Z')
                running_event = {"type": "state", "status": "RUNNING", "timestamp": run_started_at, "run_started_at": run_started_at}
                await event_queue.put(running_event)
                # Emit immediate workflow_started for planner agent
                await event_queue.put({"type": "progress", "agent": "planner", "status": "running", "message": "workflow_started", "timestamp": run_started_at})
                
                final_state = await run_workflow(session_id, query, None, event_queue)
                report_content = final_state.get("report", "")
                record = SessionRecord(
                    id=session_id,
                    query=query,
                    report=report_content
                )
                sessions = load_sessions()
                sessions.append(record)
                save_sessions(sessions)
                # Emit the report to the frontend so it can display it
                await event_queue.put({
                    "type": "report", 
                    "agent": "system", 
                    "status": "complete", 
                    "message": report_content, 
                    "fact_check_stats": final_state.get("fact_check", {}),
                    "evidence_stats": final_state.get("evidence_graph", {}),
                    "extraction_stats": final_state.get("extraction", {}),
                    "sources_stats": final_state.get("sources", {}),
                    "claim_stats": final_state.get("claims", {}),
                    "analysis_stats": final_state.get("analysis", {}),
                    "consensus_stats": final_state.get("consensus", {}),
                    "timestamp": __import__('datetime').datetime.utcnow().isoformat()
                })
                await event_queue.put({"type": "state", "status": "COMPLETED", "timestamp": __import__('datetime').datetime.utcnow().isoformat(), "terminal_reason": "COMPLETED"})
                await event_queue.put(None)
            except asyncio.CancelledError:
                # Workflow was cancelled - determine reason
                reason = cancellation_reason.get("reason", "CLIENT_DISCONNECTED")
                logger.info(f"Workflow cancelled for session {session_id}: {reason}")
                await event_queue.put({"type": "state", "status": "CANCELLED", "timestamp": __import__('datetime').datetime.utcnow().isoformat(), "terminal_reason": reason})
                await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": f"WORKFLOW_CANCELLED: {TERMINAL_REASONS.get(reason, reason)}", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
                await event_queue.put(None)
                raise
            except Exception as e:
                logger.error(f"Workflow failed for session {session_id}: {e}")
                err_msg = str(e) or type(e).__name__
                await event_queue.put({"type": "state", "status": "FAILED", "timestamp": __import__('datetime').datetime.utcnow().isoformat(), "terminal_reason": "WORKFLOW_FAILED"})
                await event_queue.put({"type": "error", "agent": "system", "status": "error", "message": err_msg, "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
                await event_queue.put(None)

        # Store a strong reference to prevent garbage collection
        task = asyncio.create_task(run_workflow_task())
        event_queue._task_ref = task
        
        # Add task cleanup on request cancellation
        req.state._workflow_task = task 

        async def event_generator():
            try:
                # Immediate dummy yield to prevent EventSourceResponse from blocking on first yield
                yield json.dumps({"type": "progress", "agent": "planner", "status": "running", "message": "Initializing...", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
                
                # Add INDEPENDENT heartbeat to keep connection alive (runs regardless of queue state)
                heartbeat_task = asyncio.create_task(_heartbeat_generator(event_queue, session_id))
                
                while True:
                    event = await event_queue.get()
                    if event is None:
                        # Send final completion event
                        yield json.dumps({"type": "stream_end", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
                        break
                    yield json.dumps(event)
                
                # Cancel heartbeat
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass
            
            except asyncio.CancelledError:
                # Client disconnected - set cancellation reason
                cancellation_reason["reason"] = "CLIENT_DISCONNECTED"
                # Cancel workflow task on disconnect
                if task and not task.done():
                    task.cancel()
                logger.info(f"SSE connection closed for session {session_id} (client disconnect)")
                yield json.dumps({"type": "stream_cancelled", "timestamp": __import__('datetime').datetime.utcnow().isoformat(), "terminal_reason": "CLIENT_DISCONNECTED"})
                    
            except Exception as e:
                logger.error(f"Event generator error for session {session_id}: {e}")
                yield json.dumps({"type": "error", "message": "Stream error", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
        
        async def _heartbeat_generator(queue: asyncio.Queue, session_id: str):
            """Send periodic heartbeat events to keep connection alive.
            
            CRITICAL: This runs INDEPENDENTLY of queue state. Heartbeats are sent
            every 15 seconds regardless of whether the queue is empty or not.
            This ensures the frontend receives heartbeats even during long-running
            LLM operations that block the workflow task.
            """
            while True:
                try:
                    await asyncio.sleep(15)  # Heartbeat every 15 seconds
                    # ALWAYS send heartbeat - do NOT check queue.empty()
                    # The queue may have progress events during slow LLM calls
                    await queue.put({
                        "type": "heartbeat", 
                        "timestamp": __import__('datetime').datetime.utcnow().isoformat(),
                        "session_id": session_id
                    })
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.error(f"Heartbeat error for session {session_id}: {e}")
                    break
        
        return EventSourceResponse(
            event_generator(),
            headers={
                "X-Accel-Buffering": "no",
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive"
            }
        )
    except Exception as e:
        logger.error(f"Stream research endpoint error: {e}")
        raise HTTPException(status_code=500, detail="Failed to start research stream")

@router.get("/api/sessions")
async def get_sessions():
    """Get all research sessions."""
    try:
        sessions = load_sessions()
        return [s.model_dump() for s in sessions]
    except Exception as e:
        logger.error(f"Failed to get sessions: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve sessions")

@router.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    """Get a specific research session by ID."""
    try:
        sessions = load_sessions()
        for s in sessions:
            if s.id == session_id:
                return s.model_dump()
        raise HTTPException(status_code=404, detail="Session not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get session {session_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve session")

@router.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str):
    """Delete a specific research session by ID."""
    try:
        sessions = load_sessions()
        new_sessions = [s for s in sessions if s.id != session_id]
        if len(sessions) == len(new_sessions):
            raise HTTPException(status_code=404, detail="Session not found")
        save_sessions(new_sessions)
        return {"message": "Session deleted", "session_id": session_id}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete session {session_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete session")
