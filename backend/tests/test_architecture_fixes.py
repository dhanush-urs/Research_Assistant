import pytest
import asyncio
from unittest.mock import patch, MagicMock

from agents.writer import run_writer
from models.schemas import (
    PlannerOutput,
    SearchOutput,
    FactCheckOutput,
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    TopicNode,
    ClaimNode,
    SourceNode,
    EntityNode,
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
        is_partial=False, verification_coverage=100.0
    )
    consensus = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)
    graph = EvidenceGraphOutput(source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
    return planner, search_out, fc_out, analyst, consensus, graph


@pytest.mark.asyncio
async def test_case_1_sources_0_claims_0(base_inputs):
    """Test Case 1: sources=0, claims=0 -> Expected: No report (Failure String)"""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    
    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "Research Failure Report" in report
    assert "No sources were retrieved." in report
    assert "**Stage Failed:** Source Collection" in report


@pytest.mark.asyncio
async def test_case_2_sources_10_claims_0(base_inputs):
    """Test Case 2: sources=10, claims=0 -> Expected: No report (Failure String)"""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    
    # Mock 10 sources
    for i in range(10):
        from models.schemas import Source
        search_out.sources.append(Source(url=f"http://example.com/{i}", title=f"Source {i}", snippet="Test snippet", domain="example.com", publication_date="unknown", freshness_label="Unknown"))
        graph.source_nodes.append(SourceNode(
            id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com",
            title=f"Source {i}", source_type="web", quality_score=80.0, status="passed"
        ))
        fc_out.documents.append(MagicMock())
        
    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "Research Failure Report" in report
    assert "Sources passed retrieval but no extractable claims were found." in report
    assert "**Stage Failed:** Claim Extraction" in report


@pytest.mark.asyncio
@patch("agents.writer._generate_section")
@patch("agents.writer.validate_report_content")
@patch("agents.writer.detect_entity_hallucinations")
async def test_case_3_sources_50_claims_200(mock_hallucination, mock_validate, mock_generate, base_inputs):
    """Test Case 3: sources=50, claims=200 -> Expected: Evidence-backed report."""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    
    from models.schemas import Source
    for i in range(50):
        search_out.sources.append(Source(url=f"http://example.com/{i}", title=f"Source {i}", snippet="Test", domain="example.com", publication_date="unknown", freshness_label="Unknown"))
        graph.source_nodes.append(SourceNode(
            id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com",
            title=f"Source {i}", source_type="web", quality_score=80.0, status="passed"
        ))
    for i in range(200):
        graph.claim_nodes.append(ClaimNode(id=f"claim_{i}", text=f"Claim {i}", subject="AI"))
        
    # We must have verified claims to pass the third check.
    # Add 1 consensus finding so verified_claims > 0
    from models.schemas import ConsensusFinding
    consensus.consensus_findings.append(ConsensusFinding(
        finding="AI improves.", confidence=90.0, confidence_explanation="Yes",
        supporting_sources=[], contradicting_sources=[], supporting_claims=[]
    ))
        
    mock_generate.return_value = "This is a valid section with a citation [[S1]]."
    mock_validate.return_value = (True, 0.0, [])
    mock_hallucination.return_value = (False, [])
    
    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "[[S1]]" in report
    assert "Downloadable Research Package" in report


@pytest.mark.asyncio
@patch("agents.writer._generate_section")
@patch("agents.writer.validate_report_content")
@patch("agents.writer.detect_entity_hallucinations")
async def test_case_4_relevance_validation(mock_hallucination, mock_validate, mock_generate, base_inputs):
    """Test Case 4: Query: Self-improving AI system, Report mentions: CRISPR -> Expected: Fail relevance validation."""
    planner, search_out, fc_out, analyst, consensus, graph = base_inputs
    
    # Provide valid minimal state to pass early gates (sources >= 5, claims >= 10)
    for i in range(5):
        graph.source_nodes.append(SourceNode(
            id=f"src_{i}", url=f"http://example.com/{i}", domain="example.com",
            title=f"Source {i}", source_type="web", quality_score=80.0, status="passed"
        ))
    for i in range(10):
        graph.claim_nodes.append(ClaimNode(id=f"claim_{i}", text=f"Claim {i}", subject="AI"))
    
    from models.schemas import ConsensusFinding
    consensus.consensus_findings.append(ConsensusFinding(
        finding="AI improves.", confidence=90.0, confidence_explanation="Yes",
        supporting_sources=[], contradicting_sources=[], supporting_claims=[]
    ))

    # The section generation returns something wildly off-topic
    mock_generate.return_value = "CRISPR gene editing is revolutionizing biology."
    
    # We will simulate the validate_report_content throwing an exception because 
    # the LLM detects "CRISPR" for an "AI" query.
    mock_validate.return_value = (False, 100.0, ["CRISPR", "genomics"])
    # Mock the hallucination detection to return no entity hallucinations
    mock_hallucination.return_value = (False, [])
    
    report = await run_writer(planner, search_out, fc_out, analyst, consensus, graph)
    assert "Validation Warning" in report
    assert "CRISPR" in report
