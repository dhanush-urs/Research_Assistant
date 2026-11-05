"""
Claim Extraction Tests - Verify claim extraction logic with mocked LLM.
"""
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
from agents.claim_extractor import extract_claims_from_document
from models.schemas import ExtractedDocument

@pytest.fixture
def mock_doc():
    return ExtractedDocument(
        title="Test Doc",
        url="https://example.com/test",
        content="This is a test chunk containing at least some words to process.",
        publication_date="2024-01-01",
        source_type="web",
        word_count=50,
        extraction_status="success"
    )

@pytest.mark.asyncio
async def test_claim_extraction_debugger_partial_failure(mock_doc):
    semaphore = asyncio.Semaphore(1)
    all_claims = []
    claims_so_far = [0]
    debugger_logs = []
    emit_cb = MagicMock()

    # Mock the LLM to return JSON with 1 valid claim and 1 invalid claim (missing required fields)
    mock_json = '''
    {
      "claims": [
        {
          "atomic_statement": "Valid claim",
          "exact_quote": "Valid claim",
          "subject": "A",
          "predicate": "is",
          "object_value": "B",
          "claim_type": "fact",
          "source_id": "src1"
        },
        {
          "atomic_statement": "Invalid claim missing fields"
        }
      ]
    }
    '''

    with patch('agents.claim_extractor.llm') as mock_llm:
        mock_response = MagicMock()
        mock_response.content = mock_json
        from unittest.mock import AsyncMock
        # The code uses llm.ainvoke (async) not invoke
        mock_llm.ainvoke = AsyncMock(return_value=MagicMock(content=mock_json))

        result = await extract_claims_from_document(
            mock_doc, semaphore, lambda *args, **kwargs: None, all_claims, claims_so_far, debugger_logs
        )

        # New return type is a dict
        assert result["success"] == True
        assert result["claims_count"] == 1
        assert len(all_claims) == 1
        assert all_claims[0].atomic_statement == "Valid claim"
        
        assert len(debugger_logs) == 1
        log = debugger_logs[0]
        assert log["Source"] == "https://example.com/test"
        assert log["Claims Generated"] == 1
        assert log["Claims Rejected"] == 1
        assert "Schema validation failure" in log["Reason"]

@pytest.mark.asyncio
async def test_claim_extraction_deduplication(mock_doc):
    semaphore = asyncio.Semaphore(1)
    all_claims = []
    claims_so_far = [0]
    debugger_logs = []
    emit_cb = MagicMock()

    mock_json = '''
    {
      "claims": [
        {
          "atomic_statement": "Duplicate claim",
          "exact_quote": "Duplicate quote 1",
          "subject": "A",
          "predicate": "is",
          "object_value": "B",
          "claim_type": "fact",
          "source_id": "src1"
        },
        {
          "atomic_statement": "Duplicate claim",
          "exact_quote": "Duplicate quote 2",
          "subject": "A",
          "predicate": "is",
          "object_value": "B",
          "claim_type": "fact",
          "source_id": "src1"
        }
      ]
    }
    '''

    with patch('agents.claim_extractor.llm') as mock_llm:
        mock_response = MagicMock()
        mock_response.content = mock_json
        from unittest.mock import AsyncMock
        # The code uses llm.ainvoke (async) not invoke
        mock_llm.ainvoke = AsyncMock(return_value=MagicMock(content=mock_json))

        result = await extract_claims_from_document(
            mock_doc, semaphore, lambda *args, **kwargs: None, all_claims, claims_so_far, debugger_logs
        )

        assert result["success"] == True
        assert result["claims_count"] == 1
        assert len(all_claims) == 1
        
        log = debugger_logs[0]
        assert log["Claims Generated"] == 1
        assert log["Claims Rejected"] == 1
        assert "Deduplication failure" in log["Reason"]

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
