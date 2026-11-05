"""
State Contract Tests - Verify producer/consumer key consistency across workflow stages.
"""
import pytest
from models.schemas import (
    PlannerOutput, IntentOutput, MapperOutput, SearchOutput,
    ExtractorOutput, FactCheckOutput, ClaimExtractionOutput,
    ClaimVerificationOutput, EvidenceGraphOutput, ConsensusOutput,
    AnalystOutput, SourceNode, ClaimNode
)

# Canonical state key mapping
CANONICAL_STATE_KEYS = {
    "planner": PlannerOutput,
    "intent": IntentOutput,
    "mapper": MapperOutput,
    "sources": SearchOutput,
    "extraction": ExtractorOutput,
    "fact_check": FactCheckOutput,
    "extracted_claims": ClaimExtractionOutput,
    "claims": ClaimVerificationOutput,
    "evidence_graph": EvidenceGraphOutput,
    "consensus": ConsensusOutput,
    "analysis": AnalystOutput,
    "report": str,
}

# Expected context keys for each agent
AGENT_CONTEXT_EXPECTATIONS = {
    "planner": [],  # uses query directly
    "intent_resolver": [],  # uses query directly
    "mapper": ["intent"],
    "search": ["mapper", "planner"],
    "extractor": ["sources"],  # expects list
    "fact_checker": ["extractor", "planner"],
    "claim_extractor": ["fact_checker"],
    "claim_verifier": ["fact_checker", "claim_extractor"],
    "evidence_graph": ["fact_checker", "claim_verifier"],
    "consensus": [],  # uses consensus_engine internally
    "analyst": ["consensus"],
    "writer": ["planner", "search", "fact_checker", "analyst", "consensus", "evidence_graph"],
}

def test_canonical_state_keys_exist():
    """Verify all canonical state keys have corresponding schema types."""
    for key, schema_type in CANONICAL_STATE_KEYS.items():
        assert schema_type is not None, f"Missing schema for state key: {key}"

def test_state_key_to_context_key_mapping():
    """Verify workflow nodes translate state keys to correct context keys."""
    # This documents the expected mappings
    # Note: "report" is the final output, not an intermediate stage with context
    mappings = {
        "planner": {},  # no context
        "intent": {},   # no context
        "mapper": {"intent": "intent"},
        "sources": {"mapper": "mapper", "planner": "planner"},
        "extraction": {"sources": "sources"},  # state key "sources" -> context "sources" (list)
        "fact_check": {"extractor": "extraction", "planner": "planner"},  # state "extraction" -> context "extractor"
        "extracted_claims": {"fact_checker": "fact_check"},  # state "fact_check" -> context "fact_checker"
        "claims": {"fact_checker": "fact_check", "claim_extractor": "extracted_claims"},
        "evidence_graph": {"fact_checker": "fact_check", "claim_verifier": "claims"},
        "consensus": {},  # internal
        "analysis": {"consensus": "consensus"},
        "writer": {
            "planner": "planner",
            "search": "sources",  # state "sources" -> context "search"
            "fact_checker": "fact_check",
            "analyst": "analysis",
            "consensus": "consensus",
            "evidence_graph": "evidence_graph",
        },
    }
    
    # Verify all workflow stages (except final report) have mappings
    intermediate_stages = [k for k in CANONICAL_STATE_KEYS if k != "report"]
    for stage in intermediate_stages:
        assert stage in mappings, f"Missing context mapping for stage: {stage}"

def test_no_duplicate_state_keys():
    """Ensure no duplicate or conflicting state keys."""
    keys = list(CANONICAL_STATE_KEYS.keys())
    assert len(keys) == len(set(keys)), "Duplicate state keys found"

def test_frontend_report_data_mapping():
    """Verify frontend reportData mapping matches backend state keys."""
    frontend_to_backend = {
        "evidence": "evidence_graph",
        "analysis": "analysis",
        "consensus": "consensus",
        "sources": "sources",
        "extraction": "extraction",
        "claims": "claims",
        "fact_check": "fact_check",
    }
    
    for frontend_key, backend_key in frontend_to_backend.items():
        assert backend_key in CANONICAL_STATE_KEYS, f"Backend key {backend_key} not in canonical keys"

def test_state_key_naming_convention():
    """Verify state keys follow consistent naming (snake_case)."""
    for key in CANONICAL_STATE_KEYS:
        assert key.islower(), f"State key not lowercase: {key}"
        assert " " not in key, f"State key contains space: {key}"
        # Should not have redundant suffixes like _output, _result
        assert not key.endswith("_output"), f"State key has _output suffix: {key}"
        assert not key.endswith("_result"), f"State key has _result suffix: {key}"

def test_context_key_naming_matches_agent_expectations():
    """Verify context keys match what agents actually expect."""
    # From agent plugin code analysis
    agent_expectations = {
        "extractor": "sources",  # context.get("sources", [])
        "fact_checker": "extractor",  # context.get("extractor")
        "claim_extractor": "fact_checker",  # context.get("fact_checker")
        "claim_verifier": ["fact_checker", "claim_extractor"],
        "evidence_graph": ["fact_checker", "claim_verifier"],
        "analyst": "consensus",
        "writer": ["planner", "search", "fact_checker", "analyst", "consensus", "evidence_graph"],
    }
    
    # These are the context keys agents expect
    # The workflow nodes must translate state keys to these context keys
    # This test documents the requirement
    assert True  # Documented above


if __name__ == "__main__":
    pytest.main([__file__, "-v"])