import pytest
import asyncio
from models.schemas import ExtractedDocument, FactCheckOutput, ClaimExtractionOutput
from agents.fact_checker_plugin import run_fact_checker
from agents.claim_extractor_plugin import run_claim_extractor
from models.schemas import ExtractorOutput

@pytest.fixture
def mock_documents():
    return [
        ExtractedDocument(
            title="Tier 1 Paper",
            url="https://nature.com/articles/1",
            content="Valid content. " * 50,
            publication_date="2023-01-01",
            source_type="journal",
            word_count=100,
            extraction_status="success",
            domain="nature.com",
            quality_score=60,
            quality_tier="Tier 1",
            status="passed"
        ),
        ExtractedDocument(
            title="Generic Blog",
            url="https://example.com/blog",
            content="Not very useful content. " * 50,
            publication_date="2023-01-01",
            source_type="blog",
            word_count=100,
            extraction_status="success",
            domain="example.com",
            quality_score=5,  # Below settings.min_extraction_quality (10)
            quality_tier="Tier 5",
            status="passed"
        )
    ]

@pytest.mark.asyncio
async def test_fact_checker_rejection_tracking(mock_documents):
    # Add a duplicate
    duplicate_doc = ExtractedDocument(
        title="Duplicate Paper",
        url="https://nature.com/articles/1",
        content="Valid content. " * 50,
        publication_date="2023-01-01",
        source_type="journal",
        word_count=100,
        extraction_status="success",
        domain="nature.com",
        quality_score=60,
        quality_tier="Tier 1",
        status="passed"
    )
    mock_documents.append(duplicate_doc)
    
    ext_out = ExtractorOutput(
        documents=mock_documents,
        total_attempted=3,
        total_successful=3,
        total_words_extracted=300,
        duration=1
    )
    
    def mock_cb(*args, **kwargs):
        pass
        
    fc_out = await run_fact_checker(ext_out, "Test Goal", mock_cb)
    
    # We expect one duplicate rejection
    rejected_count = len([d for d in fc_out.documents if d.status == "rejected"])
    assert rejected_count >= 1
    reasons = [d.reject_reason for d in fc_out.documents if d.status == "rejected" and d.reject_reason is not None]
    assert any("Duplicate" in r for r in reasons)

@pytest.mark.asyncio
async def test_claim_extractor_quality_cutoff(mock_documents):
    fc_out = FactCheckOutput(
        documents=mock_documents,
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=40.0
    )
    
    def mock_cb(*args, **kwargs):
        pass
        
    ce_out = await run_claim_extractor(fc_out, mock_cb)
    
    # Check debugger logs for the quality rejection
    logs = ce_out.debugger_logs
    rejections = [log for log in logs if "below extraction threshold" in log.get("Reason", "")]
    
    assert len(rejections) == 1
    assert rejections[0]["Source"] == "https://example.com/blog"
    assert rejections[0]["Quality Score"] == 5

@pytest.mark.asyncio
async def test_claim_extractor_skips_rejected_high_quality(mock_documents):
    # Setup: high-quality rejected document (e.g. failed relevance), lower-quality passed document
    high_quality_rejected = ExtractedDocument(
        title="Tier 1 Off-Topic",
        url="https://arxiv.org/off-topic",
        content="Valid content. " * 50,
        publication_date="2023-01-01",
        source_type="journal",
        word_count=100,
        extraction_status="success",
        domain="arxiv.org",
        quality_score=95,
        quality_tier="Tier 1",
        status="rejected"
    )
    
    low_quality_passed = ExtractedDocument(
        title="Tier 3 On-Topic",
        url="https://example.com/on-topic",
        content="Valid content. " * 50,
        publication_date="2023-01-01",
        source_type="blog",
        word_count=100,
        extraction_status="success",
        domain="example.com",
        quality_score=35,
        quality_tier="Tier 3",
        status="passed"
    )
    
    fc_out = FactCheckOutput(
        documents=[high_quality_rejected, low_quality_passed],
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=65.0
    )
    
    processed_urls = []
    
    # We patch extract_claims_from_document to just record which ones were actually processed
    from unittest.mock import patch, AsyncMock
    with patch("agents.claim_extractor_plugin.extract_claims_from_document", new_callable=AsyncMock) as mock_extract:
        mock_extract.return_value = 1
        
        # We need a wrapper that records the url
        async def side_effect(doc, *args, **kwargs):
            processed_urls.append(doc.url)
            return 1
            
        mock_extract.side_effect = side_effect
        
        def mock_cb(*args, **kwargs):
            pass
            
        await run_claim_extractor(fc_out, mock_cb)
        
    assert len(processed_urls) == 1
    assert processed_urls[0] == "https://example.com/on-topic"

@pytest.mark.asyncio
async def test_claim_extractor_edge_cases(mock_documents):
    def make_doc(url, status):
        return ExtractedDocument(
            title="Doc",
            url=url,
            content="Valid content. " * 50,
            publication_date="2023-01-01",
            source_type="journal",
            word_count=100,
            extraction_status="success",
            domain="example.com",
            quality_score=50,
            quality_tier="Tier 1",
            status=status
        )
        
    # Case 1: Rejected only
    fc_out_rejected = FactCheckOutput(
        documents=[make_doc("url1", "rejected"), make_doc("url2", "rejected")],
        conflicts=[], duplicates_removed=0, average_quality_score=50.0
    )
    
    # Case 2: Passed only
    fc_out_passed = FactCheckOutput(
        documents=[make_doc("url3", "passed"), make_doc("url4", "passed")],
        conflicts=[], duplicates_removed=0, average_quality_score=50.0
    )
    
    # Case 3: Mixed
    fc_out_mixed = FactCheckOutput(
        documents=[make_doc("url5", "passed"), make_doc("url6", "rejected")],
        conflicts=[], duplicates_removed=0, average_quality_score=50.0
    )
    
    processed_urls = []
    from unittest.mock import patch, AsyncMock
    with patch("agents.claim_extractor_plugin.extract_claims_from_document", new_callable=AsyncMock) as mock_extract:
        async def side_effect(doc, *args, **kwargs):
            processed_urls.append(doc.url)
            return 1
        mock_extract.side_effect = side_effect
        
        def mock_cb(*args, **kwargs): pass
        
        # Test rejected only -> 0 docs processed
        processed_urls.clear()
        await run_claim_extractor(fc_out_rejected, mock_cb)
        assert len(processed_urls) == 0
        
        # Test passed only -> 2 docs processed
        processed_urls.clear()
        await run_claim_extractor(fc_out_passed, mock_cb)
        assert len(processed_urls) == 2
        assert set(processed_urls) == {"url3", "url4"}
        
        # Test mixed -> 1 doc processed (only the passed one)
        processed_urls.clear()
        await run_claim_extractor(fc_out_mixed, mock_cb)
        assert len(processed_urls) == 1
        assert processed_urls[0] == "url5"
