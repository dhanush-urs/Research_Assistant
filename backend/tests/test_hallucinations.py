import pytest
import asyncio
from utils.validators import calculate_relevance_score, validate_report_content

def test_relevance_score():
    query = "self-improving AI research system"
    evidence_good = "AI models can self-improve by generating synthetic data and fine-tuning on it. Reinforcement learning from AI feedback is key."
    evidence_bad = "Genomics and proteomics are studying biomarkers for disease progression and therapeutics."
    
    score_good = calculate_relevance_score(query, evidence_good)
    score_bad = calculate_relevance_score(query, evidence_bad)
    
    assert score_good > score_bad
    assert score_bad < 0.1

@pytest.mark.asyncio
async def test_validate_report_content(monkeypatch):
    class MockLLM:
        async def ainvoke(self, messages, *args, **kwargs):
            content = messages[0].content
            if "genomics and transcriptomics" in content:
                class MockResponse:
                    content = '{"unrelated_percentage": 95.0, "forbidden_topics_found": ["genomics", "CRISPR", "biomarkers"]}'
                return MockResponse()
            else:
                class MockResponse:
                    content = '{"unrelated_percentage": 5.0, "forbidden_topics_found": []}'
                return MockResponse()

    monkeypatch.setattr("utils.validators.get_llm", lambda *args, **kwargs: MockLLM())

    query = "self-improving AI research system"
    
    report_bad = """
    # AI Research System
    
    To build this, we must study genomics and transcriptomics. 
    By applying CRISPR and looking at disease progression, we can find new biomarkers.
    Therapeutic applications are endless.
    """
    
    is_valid, unrelated_pct, forbidden = await validate_report_content(report_bad, query)
    
    assert not is_valid
    assert unrelated_pct > 10.0
    assert len(forbidden) > 0
    assert any("genomic" in f.lower() or "crispr" in f.lower() or "biomarker" in f.lower() for f in forbidden)
    
    report_good = """
    # AI Research System
    
    We need recursive self-improvement through RLHF and RLAIF.
    Neural architecture search and automated hyperparameter tuning are required.
    """
    
    is_valid, unrelated_pct, forbidden = await validate_report_content(report_good, query)
    
    assert is_valid
    assert unrelated_pct <= 10.0
