import pytest
import asyncio
from unittest.mock import AsyncMock

from agents import consensus_engine
from agents.consensus_engine import run_consensus_engine
from models.schemas import EvidenceGraphOutput, TopicNode, ClaimNode, SourceNode, Edge
from langchain_core.messages import AIMessage

def build_mock_graph():
    graph = EvidenceGraphOutput(
        source_nodes=[
            SourceNode(id="s1", url="http://s1.com", domain="s1.com", title="1", source_type="web", quality_score=80.0),
            SourceNode(id="s2", url="http://s2.com", domain="s2.com", title="2", source_type="web", quality_score=80.0)
        ],
        claim_nodes=[
            ClaimNode(id="c1", text="RAG outperforms long-context models in some benchmarks.", subject="RAG"),
            ClaimNode(id="c2", text="Long-context models are improving rapidly.", subject="Long-context")
        ],
        entity_nodes=[],
        topic_nodes=[
            TopicNode(id="t1", name="LLM Architectures")
        ],
        edges=[
            Edge(source_id="c1", target_id="t1", relationship="BELONGS_TO"),
            Edge(source_id="c2", target_id="t1", relationship="BELONGS_TO"),
            Edge(source_id="s1", target_id="c1", relationship="SUPPORTS"),
            Edge(source_id="s2", target_id="c2", relationship="CONTRADICTS")
        ]
    )
    return graph

@pytest.mark.asyncio
async def test_consensus_engine_tradeoff():
    """Test that a trade-off is correctly categorized instead of a contradiction."""
    mock_llm = AsyncMock()
    mock_llm.ainvoke.return_value = AIMessage(content='''{
        "finding": "RAG and long-context models offer different advantages.",
        "relationship": "Trade-off",
        "explanation": "RAG is better in some benchmarks while long-context models are improving."
    }''')
    
    original_llm = consensus_engine.llm
    consensus_engine.llm = mock_llm
    try:
        graph = build_mock_graph()
        output = await run_consensus_engine(graph)
        
        assert len(output.disputed_findings) == 1
        assert output.disputed_findings[0].resolution_status == "Trade-off"
    finally:
        consensus_engine.llm = original_llm

@pytest.mark.asyncio
async def test_consensus_engine_true_contradiction():
    """Test that a true contradiction is correctly mapped."""
    mock_llm = AsyncMock()
    mock_llm.ainvoke.return_value = AIMessage(content='''{
        "finding": "Sources completely disagree on this metric.",
        "relationship": "Contradiction",
        "explanation": "They measure the exact same thing but get opposite results."
    }''')
    
    original_llm = consensus_engine.llm
    consensus_engine.llm = mock_llm
    try:
        graph = build_mock_graph()
        output = await run_consensus_engine(graph)
        
        assert len(output.disputed_findings) == 1
        assert output.disputed_findings[0].resolution_status == "Contradiction"
    finally:
        consensus_engine.llm = original_llm

@pytest.mark.asyncio
async def test_consensus_engine_consensus_override():
    """Test that if the LLM decides it's actually consensus, it routes to consensus findings."""
    mock_llm = AsyncMock()
    mock_llm.ainvoke.return_value = AIMessage(content='''{
        "finding": "Overall they agree despite minor variations.",
        "relationship": "Consensus",
        "explanation": "The claims are actually complementary."
    }''')
    
    original_llm = consensus_engine.llm
    consensus_engine.llm = mock_llm
    try:
        graph = build_mock_graph()
        output = await run_consensus_engine(graph)
        
        assert len(output.disputed_findings) == 0
        assert len(output.emerging_findings) == 1
        assert output.emerging_findings[0].resolution_status == "Consensus"
    finally:
        consensus_engine.llm = original_llm

