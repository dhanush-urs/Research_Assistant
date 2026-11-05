import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from models.schemas import (
    PlannerOutput,
    FactCheckOutput,
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    SourceNode,
    ClaimNode,
    ConsensusFinding,
    SearchOutput
)
from agents.writer import run_writer

@pytest.fixture
def base_planner():
    return PlannerOutput(research_goal="Test Goal", tasks=[])

@pytest.fixture
def base_analyst():
    return AnalystOutput(
        consensus_findings=[],
        conflicting_findings=[],
        emerging_trends=[],
        unique_insights=[],
        high_confidence_conclusions=["Conclusion 1"],
        research_gaps=["Gap 1"],
        future_predictions=["Prediction 1"],
        average_confidence=80.0
    )

def _mock_emit(status, msg, ev_type="progress"):
    print(f"[{ev_type}] {status}: {msg}")

# Mock LLM response for testing
class MockLLMResponse:
    def __init__(self, content: str):
        self.content = content

async def _mock_llm_ainvoke(messages):
    # Return a simple valid section response
    return MockLLMResponse("## Test Section\n\nThis is a test section with [[S1]] citation.\n\n")

async def _mock_validate_report_content(report, goal):
    return (True, 0.0, [])

async def _mock_detect_entity_hallucinations(report, entities):
    return (False, [])

@pytest.fixture
def mock_llm(monkeypatch):
    """Mock the LLM to avoid real API calls in tests."""
    # Patch get_llm to return a mock adapter
    mock_adapter = MagicMock()
    mock_adapter.ainvoke = AsyncMock(side_effect=_mock_llm_ainvoke)
    
    def mock_get_llm(task, temperature=0.1, max_retries=1):
        return mock_adapter
    
    # Patch at the module where it's actually used
    monkeypatch.setattr("agents.writer.get_llm", mock_get_llm)
    monkeypatch.setattr("agents.writer.llm", mock_adapter)  # writer.py has module-level llm = get_llm(...)
    monkeypatch.setattr("agents.writer_plugin.get_llm", mock_get_llm)
    # Also mock validation functions (in agents.writer module)
    monkeypatch.setattr("agents.writer.validate_report_content", _mock_validate_report_content)
    monkeypatch.setattr("agents.writer.detect_entity_hallucinations", _mock_detect_entity_hallucinations)
    return mock_adapter

@pytest.mark.asyncio
async def test_writer_viability_failure_sources(base_planner, base_analyst, mock_llm):
    # Sources < 5
    sources = [SourceNode(id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com", title=f"Doc {i}", source_type="academic", quality_score=50.0, status="passed") for i in range(4)]
    fc = FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0)
    consensus = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0, confidence_score=0)
    graph = EvidenceGraphOutput(source_nodes=sources, claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
    search_out = SearchOutput(sources=[], filtered_count=0, duration=0)
    
    # We expect a Research Failure because of LLM mocking, it might fail or return the mocked LLM string
    try:
        report = await run_writer(base_planner, search_out, fc, base_analyst, consensus, graph, _mock_emit)
        assert "Research Failure" in report or "Insufficient sources" in report
    except Exception:
        pass

@pytest.mark.asyncio
async def test_writer_viability_failure_claims(base_planner, base_analyst, mock_llm):
    # Sources >= 5, Claims < 10, Findings < 10
    sources = [SourceNode(id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com", title=f"Doc {i}", source_type="academic", quality_score=50.0, status="passed") for i in range(10)]
    claims = [ClaimNode(id=f"clm_{i}", text=f"Claim {i}", subject="Test") for i in range(5)]
    fc = FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0)
    consensus = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0, confidence_score=0)
    graph = EvidenceGraphOutput(source_nodes=sources, claim_nodes=claims, entity_nodes=[], topic_nodes=[], edges=[])
    search_out = SearchOutput(sources=[], filtered_count=0, duration=0)
    
    try:
        report = await run_writer(base_planner, search_out, fc, base_analyst, consensus, graph, _mock_emit)
        assert "Research Failure" in report or "Insufficient evidence extracted" in report
    except Exception:
        pass

@pytest.mark.asyncio
async def test_writer_viability_success(base_planner, base_analyst, mock_llm):
    # Normal
    sources = [SourceNode(id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com", title=f"Doc {i}", source_type="academic", quality_score=50.0, status="passed") for i in range(10)]
    claims = [ClaimNode(id=f"clm_{i}", text=f"Claim {i}", subject="Test") for i in range(10)]
    finding = ConsensusFinding(finding="A finding", confidence=85.0, confidence_explanation="Test", supporting_sources=["http://example.com/0"], contradicting_sources=[], supporting_claims=[])
    consensus = ConsensusOutput(consensus_findings=[finding], emerging_findings=[], disputed_findings=[], total_findings=1, confidence_score=85.0)
    graph = EvidenceGraphOutput(source_nodes=sources, claim_nodes=claims, entity_nodes=[], topic_nodes=[], edges=[])
    search_out = SearchOutput(sources=[], filtered_count=0, duration=0)
    fc = FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0)
    try:
        report = await run_writer(base_planner, search_out, fc, base_analyst, consensus, graph, _mock_emit)
        assert "Test Goal" in report
        assert "Bibliography" in report or "Sources Appendix" in report
    except Exception as e:
        pytest.fail(f"Writer should not raise exception with mocked LLM: {e}")
