"""
Phase 3 verification & regression tests for Research OS.

Covers:
- Provider-specific Groq quota isolation (groq_fast=10 RPM, groq=20 RPM)
- Academic search query compaction, polite pacing, retry, and TTL cache
- Full-corpus entity grounding without arbitrary 80-entity cap
- Robust claim clustering (no zero-vector crash, multi-cluster recovery on real-like sparse claims)
- API authentication, authorization, and session-ID traversal rejection
- Zero imports from archive/legacy_v1 inside production code
"""

import pathlib
import re
import sys
import warnings
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


def test_groq_fast_and_groq_have_independent_quotas():
    from routing.model_router import ModelRouter

    r = ModelRouter()
    assert r._provider_quotas["groq_fast"]["rpm"] == 10.0
    assert r._provider_quotas["groq"]["rpm"] == 20.0
    # Exhausting groq_fast window must NOT exhaust groq window
    r._get_window("groq_fast")["requests"] = 10.0
    assert r._get_window("groq")["requests"] == 0.0


@pytest.mark.asyncio
async def test_groq_fast_pauses_at_10_rpm():
    from routing.model_router import ModelRouter

    r = ModelRouter()
    r._get_window("groq_fast")["requests"] = 10.0
    allowed = await r._apply_provider_rate_limit("groq_fast")
    assert allowed is False
    assert r._get_circuit_breaker("groq_fast").state_label() == "cooldown"
    # groq (120b) remains unaffected
    r._get_window("groq")["requests"] = 0.0
    assert await r._apply_provider_rate_limit("groq") is True


def test_academic_query_compaction():
    from services.academic_search import _compact_academic_query

    verbose = "Does increasing context length reduce the need for RAG in production LLM systems across enterprise workloads?"
    compact = _compact_academic_query(verbose, max_words=8)
    assert len(compact.split()) <= 8
    assert "RAG" in compact and "LLM" in compact


@pytest.mark.asyncio
async def test_openalex_retry_and_cache():
    from services import academic_search

    academic_search._SEARCH_CACHE.clear()
    r429 = MagicMock()
    r429.status_code = 429
    r429.headers = {"Retry-After": "0.5"}

    r200 = MagicMock()
    r200.status_code = 200
    r200.json.return_value = {
        "results": [{
            "display_name": "Cached OpenAlex Study",
            "doi": "https://doi.org/10.1000/oa1",
            "publication_year": 2025,
            "primary_location": {"landing_page_url": "https://doi.org/10.1000/oa1", "source": {"display_name": "NeurIPS"}},
            "authorships": [{"author": {"display_name": "Grace Hopper"}}],
        }]
    }
    mock_client = AsyncMock()
    mock_client.get.side_effect = [r429, r200]

    with patch("services.academic_search.asyncio.sleep", new=AsyncMock()):
        first = await academic_search.search_openalex("transformer cache test", client=mock_client)
        second = await academic_search.search_openalex("transformer cache test", client=mock_client)

    assert len(first) == 1 and first[0].title == "Cached OpenAlex Study"
    assert len(second) == 1
    # Second call served strictly from TTL cache — zero extra HTTP calls
    assert mock_client.get.call_count == 2


def test_full_corpus_entity_lookup_has_no_80_cap():
    from utils.validators import find_unmatched_entities

    # Place target entities well beyond position #100 in corpus
    filler = [f"FillerEntity{i} System" for i in range(120)]
    corpus = "\n".join(filler + ["Gemini 1.5 Pro", "DeepSeek V3", "OpenAI GPT-4o"])
    report = (
        "## Executive Summary\n\n"
        "Studies compare Gemini 1.5, OpenAI, and DeepSeek V3 against FictionalQuantumXYZ.\n"
    )
    unmatched = find_unmatched_entities(report, corpus)
    low = {u.lower() for u in unmatched}
    assert "gemini 1.5" not in low
    assert "openai" not in low
    assert "deepseek v3" not in low
    assert any("fictionalquantumxyz" in u.lower() for u in unmatched)


def test_clustering_handles_sparse_zero_vector_claims_without_collapse():
    from agents.evidence_graph_plugin import _cluster_claim_texts

    claims = [
        "Transformer attention scales quadratically with sequence length.",
        "FlashAttention optimizes GPU memory bandwidth for transformers.",
        "Long context transformers degrade when evidence sits in the middle.",
        "Mamba state-space models achieve linear time sequence modeling.",
        "State-space architectures reduce KV cache memory overhead significantly.",
        "Selective SSMs generalize better than static convolution kernels.",
        "Developer productivity gains from Copilot vary widely by seniority.",
        "AI coding assistants increase pull request churn in junior teams.",
        "Static analysis catches bugs introduced by automated code generation.",
        "the and of to a",  # stop-words only — previously crashed cosine linkage!
    ]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        labels = _cluster_claim_texts(claims)

    assert len(labels) == len(claims)
    assert labels[-1] == -1  # pure stop-word claim routed cleanly to uncategorized
    non_noise = {l for l in labels if l >= 0}
    assert len(non_noise) >= 2  # multi-topic corpus must NOT collapse to 1 cluster
    assert not any("matmul" in str(w.message).lower() for w in caught)


def test_api_auth_middleware_enforces_key_when_configured(monkeypatch):
    from config import settings
    from main import app

    monkeypatch.setattr(settings, "api_key_auth", "unit-test-secret-token-xyz")
    client = TestClient(app)

    # Health & ready remain accessible for orchestrator probes
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/ready").status_code in (200, 503)

    # Protected routes reject missing / wrong key
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/sessions", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/memory/search?q=test").status_code == 401

    # Valid X-API-Key and Bearer token both succeed
    assert client.get("/api/sessions", headers={"X-API-Key": "unit-test-secret-token-xyz"}).status_code == 200
    assert client.get("/api/sessions", headers={"Authorization": "Bearer unit-test-secret-token-xyz"}).status_code == 200

    # Path traversal rejected even when authenticated
    assert client.get("/api/sessions/..%2F..%2Fetc%2Fpasswd", headers={"X-API-Key": "unit-test-secret-token-xyz"}).status_code in (400, 404)


def test_production_code_has_zero_archive_imports():
    root = pathlib.Path(__file__).resolve().parent.parent
    prod_files = [
        p for p in root.rglob("*.py")
        if "venv" not in p.parts and "archive" not in p.parts and "tests" not in p.parts and "__pycache__" not in p.parts
    ]
    bad = []
    for p in prod_files:
        txt = p.read_text(errors="ignore")
        if re.search(r"archive\.legacy_v1|graph\.workflow\b(?!_plugin)", txt):
            bad.append(str(p))
    assert bad == [], f"Unexpected legacy imports found: {bad}"
