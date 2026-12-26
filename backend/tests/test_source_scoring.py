import pytest
import datetime
from agents.fact_checker_plugin import score_source
from models.schemas import ExtractedDocument

@pytest.fixture
def base_doc():
    return ExtractedDocument(
        title="Test Document",
        url="https://example.com",
        content="Just a standard test document with no special keywords.",
        publication_date="2020-01-01",
        source_type="web",
        word_count=100,
        extraction_status="success"
    )

def test_arxiv_is_tier2(base_doc):
    base_doc.url = "https://arxiv.org/abs/2401.12345"
    base_doc.publication_date = "2020-01-01" # explicitly old so recency is 0
    score, category, tier = score_source(base_doc)
    
    assert tier == "Tier 2"
    assert category == "Academic Preprints"
    # Base 30 + Primary Source (/abs/) 10 = 40
    assert score == 40

def test_openai_is_tier4_with_bonuses(base_doc):
    base_doc.url = "https://openai.com/research/gpt4"
    # Added keywords to trigger Benchmark Data (+10) and Methodology (+10)
    base_doc.content = "We provide the benchmark evaluation dataset and full experimental setup methodology."
    
    score, category, tier = score_source(base_doc)
    
    assert tier == "Tier 4"
    assert category == "Industry Technical Reports"
    # Base 15 + Benchmark 10 + Methodology 10 = 35
    assert score == 35

def test_peer_reviewed_tier1(base_doc):
    base_doc.url = "https://nature.com/articles/s41586"
    base_doc.source_type = "journal"
    
    score, category, tier = score_source(base_doc)
    
    assert tier == "Tier 1"
    assert category == "Peer-Reviewed Research"
    # Base 40 + Peer Reviewed 20 = 60
    assert score == 60

def test_recency_bonus(base_doc):
    base_doc.url = "https://example.com/blog"
    recent = datetime.date.today() - datetime.timedelta(days=30)
    base_doc.publication_date = recent.isoformat()
    
    score, category, tier = score_source(base_doc)
    
    assert tier == "Tier 5"
    # Base 5 + Recency 20 (0-6 months) = 25
    assert score == 25

def test_standards_body_tier3(base_doc):
    base_doc.url = "https://ietf.org/rfc/rfc9000.txt"
    
    score, category, tier = score_source(base_doc)
    
    assert tier == "Tier 3"
    assert category == "Standards Bodies"
    # Base 25 + Primary Source (/rfc/) 10 = 35
    assert score == 35
