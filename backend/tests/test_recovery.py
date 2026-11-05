import pytest
import asyncio
from graph.workflow import app_graph
from graph.workflow_plugin import ResearchState

@pytest.fixture
def base_state() -> ResearchState:
    import asyncio
    queue = asyncio.Queue()
    return {
        "session_id": "test_recovery",
        "query": "test query",
        "plan": {},
        "sources": {},
        "extraction": {},
        "analysis": {},
        "report": "",
        "progress": [],
        "logs": [],
        "event_queue": queue,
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
        "health": {"completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []}
    }

@pytest.mark.asyncio
async def test_search_zero_sources(base_state, monkeypatch):
    # Mock search to return 0 sources
    async def mock_search(*args, **kwargs):
        from models.schemas import SearchOutput
        return SearchOutput(sources=[], filtered_count=0, duration=0)
    
    monkeypatch.setattr("agents.search.run_search", mock_search)
    
    final_state = await app_graph.ainvoke(base_state)
    assert "report" in final_state
    assert len(final_state["report"]) > 0

@pytest.mark.asyncio
async def test_claim_extraction_crashes(base_state, monkeypatch):
    async def mock_extract(*args, **kwargs):
        raise RuntimeError("API Quota Exceeded")
    
    monkeypatch.setattr("agents.claim_extractor.run_claim_extractor", mock_extract)
    
    final_state = await app_graph.ainvoke(base_state)
    assert "report" in final_state
    assert len(final_state["report"]) > 0
    
    # Check that error was recorded in health
    errors = final_state.get("health", {}).get("errors", [])
    assert any("claim_extractor" in err["stage"] for err in errors)

@pytest.mark.asyncio
async def test_claim_verifier_schema_mismatch(base_state, monkeypatch):
    # Pydantic will not throw due to default fields, but if we force a type error:
    async def mock_verify(*args, **kwargs):
        raise TypeError("Schema mismatch")
        
    monkeypatch.setattr("agents.claim_verifier.run_claim_verifier", mock_verify)
    
    final_state = await app_graph.ainvoke(base_state)
    assert "report" in final_state
    assert len(final_state["report"]) > 0

@pytest.mark.asyncio
async def test_writer_crash(base_state, monkeypatch):
    async def mock_writer(*args, **kwargs):
        raise NameError("Required pipeline metrics variables are not defined")
        
    monkeypatch.setattr("agents.writer.run_writer", mock_writer)
    
    final_state = await app_graph.ainvoke(base_state)
    assert "report" in final_state
    assert len(final_state["report"]) > 0
    # Should contain the fallback failure report
    assert "Research Failure Report" in final_state["report"] or "Research Report" in final_state["report"]

@pytest.mark.asyncio
async def test_memory_exhaustion(base_state, monkeypatch):
    # Mock psutil to return 95%
    class MockMem:
        percent = 95.0
    import psutil
    monkeypatch.setattr(psutil, "virtual_memory", lambda: MockMem())
    
    final_state = await app_graph.ainvoke(base_state)
    assert "report" in final_state
    assert final_state.get("health", {}).get("degraded_mode") == True

@pytest.mark.asyncio
async def test_timeout_fallback(base_state, monkeypatch):
    # We will simulate a timeout directly by raising asyncio.TimeoutError
    async def mock_timeout(*args, **kwargs):
        raise asyncio.TimeoutError("Timed out!")
        
    monkeypatch.setattr("agents.planner.run_planner", mock_timeout)
    
    final_state = await app_graph.ainvoke(base_state)
    assert "report" in final_state
    assert len(final_state["report"]) > 0

