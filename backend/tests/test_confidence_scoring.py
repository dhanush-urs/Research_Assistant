import pytest
import asyncio
from unittest.mock import AsyncMock

from agents import consensus_engine
from agents.consensus_engine import run_consensus_engine
from models.schemas import EvidenceGraphOutput, TopicNode, ClaimNode, SourceNode, Edge
from langchain_core.messages import AIMessage

def build_graph_with_sources(supports=0, contradicts=0, domains=1, is_academic=False):
    source_nodes = []
    edges = []
    
    # 1 topic, 1 claim
    topic_nodes = [TopicNode(id="t1", name="Test Topic")]
    claim_nodes = [ClaimNode(id="c1", text="Test Claim", subject="Test")]
    edges.append(Edge(source_id="c1", target_id="t1", relationship="BELONGS_TO"))
    
    for i in range(supports):
        s_id = f"sup_{i}"
        domain = f"domain_{i % domains}.com"
        source_nodes.append(SourceNode(
            id=s_id, url=f"http://{domain}/{i}", domain=domain, title=f"Support {i}",
            source_type="academic" if is_academic else "web", quality_score=100.0,
            publication_date="2026-01-01"
        ))
        edges.append(Edge(source_id=s_id, target_id="c1", relationship="SUPPORTS"))
        
    for i in range(contradicts):
        s_id = f"con_{i}"
        domain = f"domain_con_{i}.com"
        source_nodes.append(SourceNode(
            id=s_id, url=f"http://{domain}/{i}", domain=domain, title=f"Contradict {i}",
            source_type="web", quality_score=100.0,
            publication_date="2026-01-01"
        ))
        edges.append(Edge(source_id=s_id, target_id="c1", relationship="CONTRADICTS"))
        
    return EvidenceGraphOutput(
        source_nodes=source_nodes,
        claim_nodes=claim_nodes,
        entity_nodes=[],
        topic_nodes=topic_nodes,
        edges=edges
    )

@pytest.fixture
def mock_llm_consensus():
    mock = AsyncMock()
    mock.ainvoke.return_value = AIMessage(content='''{
        "finding": "Test finding",
        "relationship": "Consensus",
        "explanation": "Test"
    }''')
    return mock

@pytest.mark.asyncio
async def test_validation_gate_rejects_weak_findings(mock_llm_consensus):
    """Test that findings with < 2 total sources or < 40% confidence are entirely rejected."""
    # 0 support, 1 contradict -> 1 total source. Should be rejected.
    graph1 = build_graph_with_sources(supports=0, contradicts=1)
    
    # 1 support, 0 contradict -> 1 total source. Should be rejected.
    graph2 = build_graph_with_sources(supports=1, contradicts=0)
    
    original_llm = consensus_engine.llm
    consensus_engine.llm = mock_llm_consensus
    try:
        output1 = await run_consensus_engine(graph1)
        output2 = await run_consensus_engine(graph2)
        
        # Should be completely empty
        assert output1.total_findings == 0
        assert len(output1.emerging_findings) == 0
        assert len(output1.consensus_findings) == 0
        
        assert output2.total_findings == 0
        assert len(output2.emerging_findings) == 0
        assert len(output2.consensus_findings) == 0
    finally:
        consensus_engine.llm = original_llm

@pytest.mark.asyncio
async def test_consensus_gate_and_severity(mock_llm_consensus):
    """Test that high confidence requires strong consensus, and severity is assigned."""
    # 5 support, 5 contradict
    # Base score should be high (volume=100, div=100, etc), but agreement is 50%.
    # Gate limits to 50 + 10 = 60%.
    # With confidence 60%, severity should be "High".
    graph = build_graph_with_sources(supports=5, contradicts=5, domains=5, is_academic=True)
    
    original_llm = consensus_engine.llm
    consensus_engine.llm = mock_llm_consensus
    try:
        output = await run_consensus_engine(graph)
        
        assert len(output.consensus_findings) == 1
        finding = output.consensus_findings[0]
        assert finding.confidence <= 60.0
        assert finding.severity == "High"
    finally:
        consensus_engine.llm = original_llm

@pytest.mark.asyncio
async def test_high_confidence_and_critical_severity(mock_llm_consensus):
    """Test that strong evidence scores well and gets Critical severity."""
    # 5 support, 0 contradict, 5 domains, academic.
    graph = build_graph_with_sources(supports=5, contradicts=0, domains=5, is_academic=True)
    
    original_llm = consensus_engine.llm
    consensus_engine.llm = mock_llm_consensus
    try:
        output = await run_consensus_engine(graph)
        
        assert len(output.consensus_findings) == 1
        finding = output.consensus_findings[0]
        assert finding.confidence > 80.0
        assert finding.severity == "Critical"
    finally:
        consensus_engine.llm = original_llm
