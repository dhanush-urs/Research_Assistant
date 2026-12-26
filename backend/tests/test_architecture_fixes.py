"""
Architecture viability & relevance validation tests migrated to production `agents.writer_plugin`.
"""
from unittest.mock import AsyncMock, patch

import pytest

from agents.writer_plugin import run_writer
from models.schemas import (
    AnalystOutput,
    ClaimNode,
    ConsensusFinding,
    ConsensusOutput,
    EvidenceGraphOutput,
    FactCheckOutput,
    PlannerOutput,
    SearchOutput,
    Source,
    SourceNode,
)


@pytest.fixture
def base_inputs():
    planner = PlannerOutput(research_goal="Self-improving AI system", tasks=[])
    search_out = SearchOutput(sources=[], filtered_count=0, duration=0.0)
    fc_out = FactCheckOutput(documents=[], conflicts=[], duplicates_removed=0, average_quality_score=0.0)
    analyst = AnalystOutput(
        consensus_findings=[], conflicting_findings=[], emerging_trends=[],
        research_gaps=[], unique_insights=[], future_predictions=[],
        high_confidence_conclusions=[], average_confidence=0.0,
        is_partial=False, verification_coverage=100.0,
    )
    consensus = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)
    graph = EvidenceGraphOutput(source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
    return planner, search_out, fc_out, analyst, consensus, graph


@pytest.mark.asyncio
async def test_case_1_sources_0_claims_0(base_inputs):
    """Test Case 1: sources=0, claims=0 -> Expected: Research Failure Report."""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "Research Failure Report" in report
    assert "No sources were retrieved from search providers." in report
    assert "**Stage Failed:** Source Collection" in report


@pytest.mark.asyncio
@patch("agents.writer_plugin.validate_report_combined", new_callable=AsyncMock)
@patch("agents.writer_plugin._generate_section", new_callable=AsyncMock)
async def test_case_2_sources_10_claims_0(mock_generate, mock_validate, base_inputs):
    """Test Case 2: sources=10 accepted, claims=0 -> preserves accepted sources & honestly reports 0 claims."""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    for i in range(10):
        search_out.sources.append(Source(
            url=f"http://example.com/{i}", title=f"Source {i}", snippet="Test snippet",
            domain="example.com", publication_date="unknown", freshness_label="Unknown",
        ))
        graph.source_nodes.append(SourceNode(
            id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com",
            title=f"Source {i}", source_type="web", quality_score=80.0, status="passed",
        ))

    mock_generate.return_value = ("## Section\n\nNo claims extracted yet [[S1]].\n\n", False)
    mock_validate.return_value = (True, 0.0, [], False, [])

    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "**Claims in Graph:** 0" in report
    assert "**Accepted Sources Used:** 10" in report
    assert "Bibliography (IEEE)" in report


@pytest.mark.asyncio
@patch("agents.writer_plugin.validate_report_combined", new_callable=AsyncMock)
@patch("agents.writer_plugin._generate_section", new_callable=AsyncMock)
async def test_case_3_sources_50_claims_200(mock_generate, mock_validate, base_inputs):
    """Test Case 3: sources=50, claims=200 -> Expected: Evidence-backed report."""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    for i in range(50):
        search_out.sources.append(Source(
            url=f"http://example.com/{i}", title=f"Source {i}", snippet="Test",
            domain="example.com", publication_date="unknown", freshness_label="Unknown",
        ))
        graph.source_nodes.append(SourceNode(
            id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com",
            title=f"Source {i}", source_type="web", quality_score=80.0, status="passed",
        ))
    for i in range(200):
        graph.claim_nodes.append(ClaimNode(id=f"claim_{i}", text=f"Claim {i}", subject="AI"))

    consensus.consensus_findings.append(ConsensusFinding(
        finding="AI improves.", confidence=90.0, confidence_explanation="Yes",
        supporting_sources=[], contradicting_sources=[], supporting_claims=[],
    ))

    mock_generate.return_value = ("## Findings\n\nThis is a valid section with a citation [[S1]].\n\n", False)
    mock_validate.return_value = (True, 0.0, [], False, [])

    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "[[S1]]" in report
    assert "Downloadable Research Package" in report


@pytest.mark.asyncio
@patch("agents.writer_plugin.validate_report_combined", new_callable=AsyncMock)
@patch("agents.writer_plugin._generate_section", new_callable=AsyncMock)
async def test_case_4_relevance_validation(mock_generate, mock_validate, base_inputs):
    """Test Case 4: off-topic report triggers Validation Warning without dropping report."""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    for i in range(5):
        graph.source_nodes.append(SourceNode(
            id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com",
            title=f"Source {i}", source_type="web", quality_score=80.0, status="passed",
        ))
    for i in range(10):
        graph.claim_nodes.append(ClaimNode(id=f"claim_{i}", text=f"Claim {i}", subject="AI"))
    consensus.consensus_findings.append(ConsensusFinding(
        finding="AI improves.", confidence=90.0, confidence_explanation="Yes",
        supporting_sources=[], contradicting_sources=[], supporting_claims=[],
    ))

    mock_generate.return_value = ("## Findings\n\nCRISPR gene editing is revolutionizing biology.\n\n", False)
    mock_validate.return_value = (False, 100.0, ["CRISPR", "genomics"], False, [])

    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "Validation Warning" in report
    assert "CRISPR" in report
