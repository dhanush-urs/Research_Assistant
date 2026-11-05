import pytest
import asyncio
from models.schemas import ClaimVerificationOutput, FactCheckOutput, ExtractedDocument
from agents.evidence_graph_plugin import EvidenceGraphAgent
from graph.workflow_plugin import evidence_graph_builder_node, register_agents

@pytest.mark.asyncio
async def test_evidence_graph_zero_claims():
    fc_docs = [
        ExtractedDocument(
            title=f"Doc {i}",
            url=f"https://example.com/{i}",
            content="test",
            publication_date="2023",
            source_type="academic",
            word_count=500,
            extraction_status="success"
        )
        for i in range(37)
    ]
    
    fc_out = FactCheckOutput(
        documents=fc_docs,
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=50.0
    )
    
    claims_out = ClaimVerificationOutput(
        verified_claims=[],
        conflicts=[],
        unverified_claims=[],
        total_rejected=0,
        duration=0
    )
    
    def cb(status, msg, ev_type="progress", **kwargs):
        print(status, msg)
    
    # Use the plugin agent through AgentRegistry for production-like testing
    from core.agent_registry import AgentRegistry
    from core.event_bus import EventBus
    from core.agent_plugin import AgentInput
    from core.plugin import PluginConfig
    
    event_bus = EventBus()
    agent_registry = AgentRegistry(event_bus)
    plugin_config = PluginConfig(plugin_id="evidence_graph", plugin_type="agent", enabled=True)
    agent = EvidenceGraphAgent(plugin_config)
    await agent_registry.register_agent(agent)
    
    input_data = AgentInput(
        query="test query",
        context={
            "claim_verifier": {
                "verified_claims": claims_out.verified_claims,
                "conflicts": claims_out.conflicts,
                "total_rejected": claims_out.total_rejected,
                "duration": claims_out.duration
            },
            "fact_checker": {
                "documents": [d.model_dump() for d in fc_out.documents],
                "conflicts": fc_out.conflicts,
                "duplicates_removed": fc_out.duplicates_removed,
                "average_quality_score": fc_out.average_quality_score,
                "duration": fc_out.duration
            }
        }
    )
    output = await agent_registry.execute_agent("evidence_graph", input_data)
    result = output.result
    
    assert len(result["source_nodes"]) == 37, f"Expected 37 sources, got {len(result['source_nodes'])}"
    print("Graph builder passed with 37 sources!")

@pytest.mark.asyncio
async def test_evidence_graph_node_persistence():
    fc_docs = [
        ExtractedDocument(
            title=f"Doc {i}",
            url=f"https://example.com/{i}",
            content="test",
            publication_date="2023",
            source_type="academic",
            word_count=500,
            extraction_status="success"
        ).model_dump()
        for i in range(2)
    ]
    
    state = {
        "session_id": "test_session",
        "query": "test query",
        "fact_check": {
            "documents": fc_docs,
            "conflicts": [],
            "duplicates_removed": 0,
            "average_quality_score": 50.0
        },
        "claims": {
            "verified_claims": [],
            "conflicts": [],
            "unverified_claims": [],
            "total_rejected": 0,
            "duration": 0
        },
        "health": {
            "completed": [],
            "failed": [],
            "warnings": [],
            "retries": {},
            "errors": []
        },
        "progress": [],
        "logs": []
    }
    
    import shutil
    from pathlib import Path
    Path("data/research_runs/test_session").mkdir(parents=True, exist_ok=True)
    
    await register_agents()
    
    try:
        res = await evidence_graph_builder_node(state)
        # Should succeed because we pass fact_check and claims which map to fact_checker and claim_verifier context
        assert len(res["evidence_graph"]["source_nodes"]) == 2
        print("Node persistence passed!")
    except Exception as e:
        print(f"Node failed: {e}")
        raise e

@pytest.mark.asyncio
async def test_evidence_graph_context_contract_missing():
    # Negative test proving missing context value produces expected controlled error fallback
    state = {
        "session_id": "test_session_missing",
        "query": "test query",
        # Missing "claims" (which provides "claim_verifier" context)
        "fact_check": {
            "documents": [],
            "conflicts": [],
            "duplicates_removed": 0,
            "average_quality_score": 50.0
        },
        "health": {
            "completed": [], "failed": [], "warnings": [], "retries": {}, "errors": []
        },
        "progress": [], "logs": []
    }
    
    await register_agents()
    
    res = await evidence_graph_builder_node(state)
    # The plugin catches the ValueError and returns an empty fallback
    assert res["evidence_graph"]["source_nodes"] == []
    assert res["evidence_graph"]["claim_nodes"] == []
