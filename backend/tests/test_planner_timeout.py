import pytest
import asyncio
from unittest.mock import patch, AsyncMock
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from graph.workflow_plugin import _run_agent, AgentFailureError, planner_node

@pytest.mark.asyncio
async def test_run_agent_raises_agent_failure_error_on_timeout():
    state = {
        "session_id": "test-session",
        "query": "Test query",
        "planner": {},
        "progress": [],
        "logs": [],
        "event_queue": asyncio.Queue(),
        "health": {"completed": [], "failed": [], "warnings": [], "retries": {}}
    }
    
    async def slow_coro():
        await asyncio.sleep(1)
        return {"success": True}
        
    with patch("graph.workflow_plugin.TIMEOUTS", {"planner": 0.1}):
        with pytest.raises(AgentFailureError) as exc:
            await _run_agent(state, "planner", slow_coro, fallback_result=None, max_retries=1)
            
        assert exc.value.agent == "planner"
        assert exc.value.error_type in ["TimeoutError", "asyncio.exceptions.TimeoutError", "Timeout"]
        assert exc.value.correlation_id == "test-session"

@pytest.mark.asyncio
async def test_planner_node_handles_timeout():
    state = {
        "session_id": "test-session",
        "query": "Test query",
        "planner": {},
        "progress": [],
        "logs": [],
        "event_queue": asyncio.Queue(),
        "health": {"completed": [], "failed": [], "warnings": [], "retries": {}}
    }
    
    async def mock_execute_agent(agent_name, input_data):
        await asyncio.sleep(1)
        return None
        
    with patch("graph.workflow_plugin.agent_registry.execute_agent", new_callable=AsyncMock) as mock_exec:
        mock_exec.side_effect = mock_execute_agent
        with patch("graph.workflow_plugin.TIMEOUTS", {"planner": 0.1}):
            with pytest.raises(AgentFailureError):
                await planner_node(state)
