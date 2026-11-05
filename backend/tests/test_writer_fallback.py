import pytest
import asyncio
from models.schemas import EvidenceGraphOutput, SourceNode, ClaimNode
from agents.writer_plugin import WriterAgent
from core.agent_plugin import AgentInput, PluginConfig

@pytest.mark.asyncio
async def test_writer_fallback_preserves_bibliography(monkeypatch):
    # Mock run_writer to raise an exception
    async def mock_run_writer(*args, **kwargs):
        raise Exception("Simulated top-level writer crash")
        
    import agents.writer_plugin
    monkeypatch.setattr(agents.writer_plugin, "run_writer", mock_run_writer)
    
    # Create test data
    graph = EvidenceGraphOutput(
        source_nodes=[
            SourceNode(id="1", url="https://example.com/test", title="Test Doc", domain="example.com", status="passed", quality_score=95.0, extraction_status="success", freshness_label="0-6 Months", source_type="academic")
        ],
        claim_nodes=[],
        entity_nodes=[],
        topic_nodes=[],
        edges=[]
    )
    
    # Initialize writer
    config = PluginConfig(plugin_id="writer", plugin_type="agent", enabled=True)
    writer = WriterAgent(config)
    await writer.initialize()
    
    # Create input data
    input_data = AgentInput(
        query="test query",
        context={
            "evidence_graph": graph
        }
    )
    
    # Execute writer
    result = await writer.execute(input_data)
    
    # Verify fallback
    report = result.result.get("report", "")
    
    assert result.status == "completed"
    assert result.metadata.get("fallback") is True
    assert "Research Report: Error" in report
    
    # Verify bibliography was preserved
    assert "Recovered Bibliography (IEEE)" in report
    assert "https://example.com/test" in report
    assert "Test Doc" in report
