"""
Claim Extraction Tests - Verify production claim_extractor_plugin logic with mocked LLM.
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from agents.claim_extractor_plugin import extract_claims_from_document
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
        extraction_status="success",
    )


@pytest.mark.asyncio
async def test_claim_extraction_debugger_partial_failure(mock_doc):
    semaphore = asyncio.Semaphore(1)
    rate_limiter = asyncio.Semaphore(5)
    all_claims = []
    claims_so_far = [0]
    debugger_logs = []

    mock_json = """
    {
      "claims": [
        {
          "atomic_statement": "Valid claim text here",
          "exact_quote": "Valid claim text here",
          "subject": "A",
          "predicate": "is",
          "object_value": "B",
          "claim_type": "fact",
          "source_id": "src1"
        },
        {
          "atomic_statement": "short"
        }
      ]
    }
    """

    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(return_value=MagicMock(content=mock_json))

    result = await extract_claims_from_document(
        mock_doc,
        semaphore,
        lambda *args, **kwargs: None,
        all_claims,
        claims_so_far,
        llm=mock_llm,
        rate_limiter=rate_limiter,
        seen_norm_claims=set(),
        debugger_logs=debugger_logs,
    )

    assert result == 1
    assert len(all_claims) == 1
    assert all_claims[0].atomic_statement == "Valid claim text here"
    assert len(debugger_logs) == 1
    assert debugger_logs[0]["Source"] == "https://example.com/test"
    assert debugger_logs[0]["Claims Rejected"] == 1


@pytest.mark.asyncio
async def test_claim_extraction_deduplication(mock_doc):
    semaphore = asyncio.Semaphore(1)
    rate_limiter = asyncio.Semaphore(5)
    all_claims = []
    claims_so_far = [0]
    debugger_logs = []

    mock_json = """
    {
      "claims": [
        {
          "atomic_statement": "Duplicate claim statement",
          "exact_quote": "Duplicate quote 1",
          "subject": "A",
          "predicate": "is",
          "object_value": "B",
          "claim_type": "fact",
          "source_id": "src1"
        },
        {
          "atomic_statement": "Duplicate claim statement",
          "exact_quote": "Duplicate quote 2",
          "subject": "A",
          "predicate": "is",
          "object_value": "B",
          "claim_type": "fact",
          "source_id": "src1"
        }
      ]
    }
    """

    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(return_value=MagicMock(content=mock_json))

    result = await extract_claims_from_document(
        mock_doc,
        semaphore,
        lambda *args, **kwargs: None,
        all_claims,
        claims_so_far,
        llm=mock_llm,
        rate_limiter=rate_limiter,
        seen_norm_claims=set(),
        debugger_logs=debugger_logs,
    )

    assert result == 1
    assert len(all_claims) == 1
    assert len(debugger_logs) == 1
    assert debugger_logs[0]["Claims Rejected"] == 1
    assert "Deduplication" in debugger_logs[0]["Reason"]
