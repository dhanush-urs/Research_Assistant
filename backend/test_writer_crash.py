import pytest
from graph.workflow_plugin import writer_node

@pytest.mark.asyncio
async def test_run():
    state = {
        "query": "test", 
        "session_id": "test_id", 
        "progress": [], 
        "logs": [], 
        "event_queue": None
    }
    # writer_node might try to put on event_queue, let's just make it a dummy queue
    import asyncio
    state["event_queue"] = asyncio.Queue()
    result = await writer_node(state)
    assert result is not None
