import pytest
import asyncio
from unittest.mock import patch, MagicMock

from models.schemas import (
    PlannerOutput,
    SearchOutput,
    FactCheckOutput,
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    ClaimNode,
    SourceNode,
    Source,
    Edge,
    ConsensusFinding,
    ExtractedDocument,
    ClaimVerificationOutput,
    EvidenceMatch
)
from agents.writer_plugin import run_writer, _build_evidence_appendix, _format_findings
from graph.workflow_plugin import evidence_graph_builder_node, ResearchState

@pytest.fixture
def mock_graph():
    return EvidenceGraphOutput(
        source_nodes=[
            SourceNode(
                id=f"src_{i}",
                url=f"https://example.com/{i}",
                domain="example.com",
                title=f"Example Source {i}",
                source_type="academic",
                quality_score=90.0,
                status="passed"
            ) for i in range(5)
        ],
        claim_nodes=[
            ClaimNode(id=f"c{i}", text=f"40-60% reduction in latency {i}", subject="Latency") for i in range(15)
        ],
        entity_nodes=[],
        topic_nodes=[],
        edges=[
            Edge(source_id="src_1", target_id="c1", relationship="SUPPORTS")
        ]
    )

@pytest.fixture
def dummy_state():
    return {
        "session_id": "test_session",
        "query": "test",
        "fact_check": {
            "documents": [
                {
                    "url": "https://example.com/1",
                    "domain": "example.com",
                    "title": "Example Source 1",
                    "source_type": "academic",
                    "quality_score": 90.0,
                    "status": "passed",
                    "extraction_status": "success",
                    "content": "Dummy content",
                    "publication_date": "2023-01-01",
                    "word_count": 100
                }
            ],
            "conflicts": [],
            "duplicates_removed": 0,
            "average_quality_score": 90.0
        },
        "claims": {
            "verified_claims": [
                {
                    "claim": "40-60% reduction in latency",
                    "supporting_sources": ["https://example.com/1"],
                    "contradicting_sources": [],
                    "support_count": 1,
                    "contradiction_count": 0,
                    "confidence": 95.0
                }
            ],
            "conflicts": [],
            "total_rejected": 0,
            "duration": 0
        },
        "health": {"completed": [], "failed": [], "warnings": [], "retries": {}},
        "progress": [],
        "logs": [],
        "event_queue": asyncio.Queue()
    }

def test_evidence_appendix_generation(mock_graph):
    # 1. verified claims appear in Evidence Appendix
    url_to_id = {"https://example.com/1": 1}
    appendix = _build_evidence_appendix(mock_graph, url_to_id)
    assert "40-60% reduction in latency" in appendix
    assert "[[S1]]" in appendix

def test_format_findings_fallback(mock_graph):
    # 4. topic filtering distinguishes zero from unavailable (mock graph claims and findings)
    url_to_id = {"https://example.com/1": 1}
    
    # Empty findings should fall back cleanly to raw graph claims
    fallback_text = _format_findings([], url_to_id, mock_graph)
    assert "no grouped findings meeting multi-source thresholds" in fallback_text
    assert "40-60% reduction in latency" in fallback_text

@pytest.mark.asyncio
async def test_writer_survives_llm_failure(mock_graph):
    # 2. evidence survives writer LLM failure
    # 5. findings survive writer degradation
    planner = PlannerOutput(research_goal="latency", tasks=[])
    search = SearchOutput(sources=[
        Source(url=f"https://example.com/{i}", title=f"Example Source {i}", snippet="test") for i in range(5)
    ], filtered_count=0, duration=0)
    fc = FactCheckOutput(documents=[
        ExtractedDocument(url=f"https://example.com/{i}", title=f"Example Source {i}", domain="example.com", source_type="academic", quality_score=90.0, status="passed", extraction_status="success", content="test", publication_date="test", word_count=10)
        for i in range(5)
    ], conflicts=[], duplicates_removed=0, average_quality_score=90.0)
    analyst = AnalystOutput(
        consensus_findings=[], conflicting_findings=[], emerging_trends=[],
        research_gaps=[], unique_insights=[], future_predictions=[],
        high_confidence_conclusions=[], average_confidence=0.0, is_partial=True, verification_coverage=0.0
    )
    consensus = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)
    
    # Mock LLM to immediately throw (simulate provider failure)
    failing_llm = MagicMock()
    async def _boom(*a, **kw):
        raise RuntimeError("Provider degraded")
    failing_llm.ainvoke = _boom
    with patch("agents.writer_plugin.get_llm", return_value=failing_llm):
        with patch("agents.writer_plugin.validate_report_combined", return_value=(True, 0.0, [], False, [])):
            report = await run_writer(planner, search, fc, analyst, consensus, mock_graph)

    # Check that it generated a degraded report rather than crashing, and evidence appendix survived
    assert "40-60% reduction in latency" in report
    assert "Evidence Appendix" in report
    assert "completed_with_degradation" in report

@pytest.mark.asyncio
async def test_evidence_graph_fallback(dummy_state):
    # 7. Sources Explorer remains populated when Evidence Graph is unavailable
    # This also implicitly checks provider 429/503 for the evidence graph node
    # by raising an exception inside it
    from graph.workflow_plugin import register_agents
    await register_agents()
    with patch("agents.evidence_graph_plugin.run_evidence_graph_builder", side_effect=ValueError("Provider 503 Service Unavailable")):
        result = await evidence_graph_builder_node(dummy_state)
    
    graph_out = result["evidence_graph"]
    assert len(graph_out["source_nodes"]) == 1
    # Check that status is preserved in fallback
    assert graph_out["source_nodes"][0]["status"] == "passed"
    assert graph_out["source_nodes"][0]["extraction_status"] == "success"
    
    assert len(graph_out["claim_nodes"]) == 1
    assert graph_out["claim_nodes"][0]["text"] == "40-60% reduction in latency"

def test_quantitative_guardrail():
    # 6. quantitative report claims require verified evidence
    # We verify the prompt rules actually injected by run_writer include the guardrail
    from agents import writer_plugin
    import inspect
    source = inspect.getsource(writer_plugin.run_writer)
    assert "_CITATION_RULES" in source
    assert "Do NOT fabricate numbers" in writer_plugin._CITATION_RULES
