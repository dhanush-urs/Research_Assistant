from fastapi import APIRouter, HTTPException, Request
from sse_starlette.sse import EventSourceResponse
from models.schemas import ResearchRequest, SessionRecord
from graph.workflow import app_graph
import asyncio
import json
import os
from config import settings

router = APIRouter()

def load_sessions() -> list[SessionRecord]:
    if not os.path.exists(settings.storage_path):
        return []
    try:
        with open(settings.storage_path, "r") as f:
            data = json.load(f)
            return [SessionRecord(**item) for item in data]
    except Exception:
        return []

def save_sessions(sessions: list[SessionRecord]):
    os.makedirs(os.path.dirname(settings.storage_path), exist_ok=True)
    with open(settings.storage_path, "w") as f:
        json.dump([s.model_dump() for s in sessions], f)

@router.post("/api/research/stream")
async def stream_research(request: ResearchRequest, req: Request):
    print(f"Backend API: Received /api/research/stream request for query: {request.query}")
    event_queue = asyncio.Queue()
    import uuid
    session_id = str(uuid.uuid4())
    
    async def run_workflow():
        print(f"Backend API: run_workflow task started for session {session_id}")
        await event_queue.put({"type": "state", "status": "INITIALIZING", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
        await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "PIPELINE_CREATED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
        await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "PIPELINE_PERSISTED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
        await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "JOB_ENQUEUED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
        await event_queue.put({"type": "log", "agent": "system", "status": "info", "message": "WORKER_PICKED_UP_JOB", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
        
        state = {
            "session_id": session_id,
            "query": request.query,
            "plan": {},
            "sources": {},
            "extraction": {},
            "analysis": {},
            "report": "",
            "progress": [],
            "logs": [],
            "event_queue": event_queue,
            "intent": {},
            "planner": {},
            "mapper": {},
            "fact_check": {},
            "extracted_claims": {},
            "claims": {},
            "evidence": {},
            "clustered_evidence": {},
            "evidence_graph": {},
            "consensus": {},
            "session_metrics": {},
        }
        try:
            await event_queue.put({"type": "state", "status": "RUNNING", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            final_state = await app_graph.ainvoke(state)
            record = SessionRecord(
                query=request.query,
                report=final_state["report"]
            )
            sessions = load_sessions()
            sessions.append(record)
            save_sessions(sessions)
            await event_queue.put({"type": "state", "status": "COMPLETED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            await event_queue.put(None)
        except Exception as e:
            await event_queue.put({"type": "state", "status": "FAILED", "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            await event_queue.put({"type": "error", "agent": "system", "status": "error", "message": str(e), "timestamp": __import__('datetime').datetime.utcnow().isoformat()})
            await event_queue.put(None)

    asyncio.create_task(run_workflow())

    async def event_generator():
        while True:
            if await req.is_disconnected():
                break
            event = await event_queue.get()
            if event is None:
                break
            yield json.dumps(event)
    
    return EventSourceResponse(
        event_generator(),
        headers={
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive"
        }
    )

@router.get("/api/sessions")
async def get_sessions():
    return load_sessions()

@router.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    sessions = load_sessions()
    for s in sessions:
        if s.id == session_id:
            return s
    raise HTTPException(status_code=404, detail="Session not found")

@router.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str):
    sessions = load_sessions()
    new_sessions = [s for s in sessions if s.id != session_id]
    if len(sessions) == len(new_sessions):
        raise HTTPException(status_code=404, detail="Session not found")
    save_sessions(new_sessions)
    return {"message": "Session deleted"}
