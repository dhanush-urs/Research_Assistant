"""
Workflow recovery tests migrated to the production LangGraph + AgentRegistry workflow
(`graph.workflow_plugin.run_workflow`).
"""
import asyncio
from unittest.mock import patch

import pytest

from core.agent_plugin import AgentOutput
from graph.workflow_plugin import agent_registry, run_workflow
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


def _ok_output(payload):
    data = payload.model_dump() if hasattr(payload, "model_dump") else payload
    return AgentOutput(result=data, status="completed", duration_seconds=0.0, tokens_used=0, metadata={})


@pytest.fixture
def stage_outputs():
    return {
        "planner": PlannerOutput(research_goal="test query", tasks=["task 1"]),
        "intent_resolver": IntentOutput(user_query="test query", resolved_topic="test query", domain="tech", aliases=[], scale="small"),
        "mapper": MapperOutput(topic="test query", subtopics=["subtopic 1"]),
        "search": SearchOutput(sources=[], filtered_count=0, duration=0),
        "extractor": ExtractorOutput(documents=[], total_attempted=0, total_successful=0, total_words_extracted=0, duration=0),
        "fact_checker": FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0),
        "claim_extractor": ClaimExtractionOutput(claims=[], total_extracted=0, duration=0),
        "claim_verifier": ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0, duration=0),
        "evidence_graph": EvidenceGraphOutput(source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[]),
        "analyst": AnalystOutput(
            consensus_findings=[], conflicting_findings=[], emerging_trends=[],
            research_gaps=[], unique_insights=[], future_predictions=[],
            high_confidence_conclusions=[], average_confidence=0.0, is_partial=True,
        ),
        "writer": {"report": "# Research Report: test query\n\nMocked recovery report."},
    }


@pytest.fixture
def mock_registry(monkeypatch, stage_outputs):
    async def _fake_execute(agent_id, input_data):
        return _ok_output(stage_outputs[agent_id])

    monkeypatch.setattr(agent_registry, "execute_agent", _fake_execute)
    monkeypatch.setattr(
        "agents.consensus_engine.run_consensus_engine",
        lambda *a, **kw: _async_val(ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)),
    )


async def _async_val(v):
    return v


@pytest.mark.asyncio
async def test_search_zero_sources(mock_registry):
    final_state = await run_workflow("test_recovery", "test query", event_queue=asyncio.Queue())
    assert "report" in final_state
    assert len(final_state["report"]) > 0


@pytest.mark.asyncio
async def test_claim_extraction_crashes(mock_registry, monkeypatch, stage_outputs):
    async def _execute_with_fail(agent_id, input_data):
        if agent_id == "claim_extractor":
            raise RuntimeError("API Quota Exceeded")
        if agent_id == "fact_checker":
            return _ok_output({"documents": [{"url": "https://a.edu", "status": "passed", "title": "A", "domain": "a.edu"}], "conflicts": [], "duplicates_removed": 0, "average_quality_score": 80.0})
        return _ok_output(stage_outputs[agent_id])

    monkeypatch.setattr(agent_registry, "execute_agent", _execute_with_fail)
    final_state = await run_workflow("test_recovery", "test query", event_queue=asyncio.Queue())
    assert "report" in final_state and len(final_state["report"]) > 0
    errors = final_state.get("health", {}).get("errors", [])
    assert any("claim_extractor" in err["stage"] for err in errors)


@pytest.mark.asyncio
async def test_claim_verifier_schema_mismatch(mock_registry, monkeypatch, stage_outputs):
    async def _execute_with_fail(agent_id, input_data):
        if agent_id == "claim_verifier":
            raise TypeError("Schema mismatch")
        if agent_id == "fact_checker":
            return _ok_output({"documents": [{"url": "https://a.edu", "status": "passed", "title": "A", "domain": "a.edu"}], "conflicts": [], "duplicates_removed": 0, "average_quality_score": 80.0})
        return _ok_output(stage_outputs[agent_id])

    monkeypatch.setattr(agent_registry, "execute_agent", _execute_with_fail)
    final_state = await run_workflow("test_recovery", "test query", event_queue=asyncio.Queue())
    assert "report" in final_state and len(final_state["report"]) > 0


@pytest.mark.asyncio
async def test_writer_crash(mock_registry, monkeypatch, stage_outputs):
    async def _execute_with_fail(agent_id, input_data):
        if agent_id == "writer":
            raise NameError("Required pipeline metrics variables are not defined")
        return _ok_output(stage_outputs[agent_id])

    monkeypatch.setattr(agent_registry, "execute_agent", _execute_with_fail)
    final_state = await run_workflow("test_recovery", "test query", event_queue=asyncio.Queue())
    assert "Research Report" in final_state["report"]


@pytest.mark.asyncio
async def test_memory_exhaustion(mock_registry, monkeypatch):
    class MockMem:
        percent = 95.0

    import psutil
    monkeypatch.setattr(psutil, "virtual_memory", lambda: MockMem())
    final_state = await run_workflow("test_recovery", "test query", event_queue=asyncio.Queue())
    assert final_state.get("health", {}).get("degraded_mode") is True


@pytest.mark.asyncio
async def test_timeout_fallback(mock_registry, monkeypatch, stage_outputs):
    from graph.workflow_plugin import AgentFailureError

    async def _execute_with_timeout(agent_id, input_data):
        if agent_id == "planner":
            raise asyncio.TimeoutError("Timed out!")
        return _ok_output(stage_outputs[agent_id])

    monkeypatch.setattr(agent_registry, "execute_agent", _execute_with_timeout)
    with pytest.raises(AgentFailureError) as exc_info:
        await run_workflow("test_recovery", "test query", event_queue=asyncio.Queue())
    assert exc_info.value.agent == "planner"

    # Downstream stage timeout falls back cleanly without crashing the pipeline
    async def _downstream_timeout(agent_id, input_data):
        if agent_id == "intent_resolver":
            raise asyncio.TimeoutError("Timed out!")
        return _ok_output(stage_outputs[agent_id])

    monkeypatch.setattr(agent_registry, "execute_agent", _downstream_timeout)
    final_state = await run_workflow("test_recovery", "test query", event_queue=asyncio.Queue())
    assert "report" in final_state and len(final_state["report"]) > 0
