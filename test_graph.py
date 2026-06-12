import asyncio
from backend.graph.workflow import app_graph
from backend.api.routes import event_queue

async def main():
    state = {
        "session_id": "123",
        "query": "test query",
        "plan": {},
        "sources": {},
        "extraction": {},
        "analysis": {},
        "report": "",
        "progress": [],
        "logs": [],
        "event_queue": asyncio.Queue()
    }
    try:
        await app_graph.ainvoke(state)
        print("Success")
    except Exception as e:
        print("Error:", e)

asyncio.run(main())
