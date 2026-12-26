"""
Phase 2 verification & regression tests for Research OS.

Covers:
- Env precedence (PREFER_DOTENV=1 vs standard OS env precedence) and secret-free warning
- Free general web search connectors (Wikipedia, HN Algolia, DDG Instant) + SearchAgent fallback
- Crossref 429 Retry-After polite retry
- SSE reconnect replay, explicit USER_CANCELLED, terminal-state monotonicity, restart recovery
- Session isolation across research_sessions, memory_chunks, and sources ownership preservation
- Export content correctness (PDF text/headings/URLs/fonts, DOCX paragraphs/tables, MD, CSV, JSON, BibTeX)
"""

import asyncio
import csv
import io
import json
import os
import re
import sys
import tempfile
import warnings
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# ---------------------------------------------------------------------------
# 1. Env Precedence Tests
# ---------------------------------------------------------------------------

def test_settings_env_precedence_modes(monkeypatch, tmp_path):
    """Standard mode prefers OS env; PREFER_DOTENV=1 prefers .env file."""
    env_file = tmp_path / ".env"
    env_file.write_text("NVIDIA_API_KEY=from_dotenv_file_value\n", encoding="utf-8")

    import config

    monkeypatch.setenv("NVIDIA_API_KEY", "from_os_env_value")
    monkeypatch.delenv("PREFER_DOTENV", raising=False)
    s_default = config.Settings(_env_file=str(env_file))
    assert s_default.nvidia_api_key == "from_os_env_value"

    monkeypatch.setenv("PREFER_DOTENV", "1")
    s_prefer = config.Settings(_env_file=str(env_file))
    assert s_prefer.nvidia_api_key == "from_dotenv_file_value"


def test_env_dotenv_mismatch_warning_redacts_secrets(monkeypatch, caplog, tmp_path):
    """Mismatch warning must NEVER emit either secret value."""
    import llm

    fake_os = "nvapi-FAKE_OS_SECRET_123456"
    fake_file = "nvapi-FAKE_FILE_SECRET_789012"
    monkeypatch.setenv("NVIDIA_API_KEY", fake_os)
    monkeypatch.delenv("PREFER_DOTENV", raising=False)

    with patch("dotenv.dotenv_values", return_value={"NVIDIA_API_KEY": fake_file}), \
         patch.object(Path, "exists", return_value=True), \
         caplog.at_level("WARNING", logger="llm"):
        llm._warn_on_env_dotenv_mismatch()

    joined = " ".join(r.message for r in caplog.records)
    assert "NVIDIA_API_KEY" in joined
    assert fake_os not in joined
    assert fake_file not in joined


# ---------------------------------------------------------------------------
# 2. Free General Web Search & Fallback Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_free_web_search_connectors_and_dedup():
    from services.free_web_search import (
        run_free_web_search,
        search_ddg_instant,
        search_hn_algolia,
        search_wikipedia,
    )

    def _make_resp(status, payload):
        r = MagicMock()
        r.status_code = status
        r.json.return_value = payload
        return r

    wiki_resp = _make_resp(200, {
        "query": {"search": [{"title": "Retrieval-augmented generation", "snippet": "<b>RAG</b> improves grounding.", "timestamp": "2026-01-10T00:00:00Z"}]}
    })
    hn_resp = _make_resp(200, {
        "hits": [
            {"title": "Long context vs RAG", "url": "https://example.org/rag-post", "created_at": "2026-02-01T00:00:00Z", "points": 120, "num_comments": 45},
            {"title": "Ask HN without URL", "url": None},
        ]
    })
    ddg_resp = _make_resp(200, {
        "Heading": "RAG",
        "AbstractURL": "https://en.wikipedia.org/wiki/Retrieval-augmented_generation",
        "AbstractText": "RAG combines retrieval with generation.",
        "RelatedTopics": [{"FirstURL": "https://example.edu/paper", "Text": "Academic overview of RAG"}],
    })

    mock_client = AsyncMock()
    mock_client.get.side_effect = lambda url, **kw: (
        wiki_resp if "wikipedia" in url else (hn_resp if "algolia" in url else ddg_resp)
    )

    w = await search_wikipedia("RAG", client=mock_client)
    h = await search_hn_algolia("RAG", client=mock_client)
    d = await search_ddg_instant("RAG", client=mock_client)
    assert len(w) == 1 and w[0].source_connector == "wikipedia"
    assert len(h) == 1 and h[0].source_connector == "hn_algolia"
    assert len(d) == 2 and d[0].source_connector == "ddg_instant"

    # Full runner deduplicates the duplicate Wikipedia URL between Wikipedia and DDG
    with patch("services.free_web_search.httpx.AsyncClient") as cls_mock:
        inst = AsyncMock()
        inst.get.side_effect = mock_client.get.side_effect
        inst.__aenter__.return_value = inst
        inst.__aexit__.return_value = False
        cls_mock.return_value = inst
        sources, stats = await run_free_web_search("RAG", max_results_per_connector=3)

    urls = [s.url for s in sources]
    assert len(urls) == 3  # wiki (deduped with ddg abstract), hn, ddg related
    assert stats["unique_sources"] == 3


@pytest.mark.asyncio
async def test_search_plugin_uses_free_web_without_tavily():
    from agents.search_plugin import run_search
    from models.schemas import MapperOutput, PlannerOutput, Source

    free_src = Source(
        title="Free Web Article",
        url="https://research.example.edu/rag",
        snippet="Long context evaluation.",
        credibility_score=0.6,
        domain="research.example.edu",
        source_connector="wikipedia",
    )

    with patch("agents.search_plugin._has_real_tavily_key", return_value=False), \
         patch("agents.search_plugin.run_free_web_search", new=AsyncMock(return_value=([free_src], {"per_connector_counts": {"wikipedia": 1}}))) as mock_free, \
         patch("agents.search_plugin.run_academic_search", new=AsyncMock(return_value=([], {"per_connector_counts": {}}))):
        out = await run_search(
            MapperOutput(topic="RAG vs long context", subtopics=["latency"]),
            PlannerOutput(research_goal="Compare RAG vs long context", tasks=[]),
            lambda *a, **kw: None,
            tavily_client=None,
        )

    assert mock_free.await_count >= 1
    assert any(s.url == "https://research.example.edu/rag" for s in out.sources)


@pytest.mark.asyncio
async def test_crossref_retries_once_on_429():
    from services.academic_search import search_crossref

    r429 = MagicMock()
    r429.status_code = 429
    r429.headers = {"Retry-After": "0.5"}

    r200 = MagicMock()
    r200.status_code = 200
    r200.json.return_value = {
        "message": {
            "items": [{
                "title": ["Sample Peer Paper"],
                "DOI": "10.1000/test123",
                "URL": "https://doi.org/10.1000/test123",
                "author": [{"given": "Ada", "family": "Lovelace"}],
                "issued": {"date-parts": [[2025, 3, 1]]},
            }]
        }
    }

    mock_client = AsyncMock()
    mock_client.get.side_effect = [r429, r200]
    with patch("services.academic_search.asyncio.sleep", new=AsyncMock()) as sleep_mock:
        res = await search_crossref("test", client=mock_client)

    assert mock_client.get.call_count == 2
    assert sleep_mock.await_count >= 1  # Retry-After + polite per-host pacing
    assert len(res) == 1
    assert res[0].doi == "10.1000/test123"


# ---------------------------------------------------------------------------
# 3. SSE Reconnect, Cancel, Monotonicity, Restart Recovery & Session Isolation
# ---------------------------------------------------------------------------

def test_sse_reconnect_replay_and_monotonic_terminal_state():
    from api import routes

    sid = "sess-replay-test-001"
    run_info = {
        "session_id": sid,
        "query": "Test query",
        "status": "RUNNING",
        "started_at": "2026-12-25T00:00:00Z",
        "seq": 0,
        "events": [],
        "cancellation_reason": None,
        "task": None,
    }
    routes._ACTIVE_RUNS[sid] = run_info
    try:
        routes._record_event(run_info, {"type": "state", "status": "RUNNING"})
        routes._record_event(run_info, {"type": "progress", "agent": "search", "status": "complete"})
        routes._record_event(run_info, {"type": "state", "status": "COMPLETED"})
        # Attempt to regress terminal state back to RUNNING — must stay COMPLETED
        routes._record_event(run_info, {"type": "state", "status": "RUNNING"})
        assert run_info["status"] == "COMPLETED"

        from main import app
        client = TestClient(app)
        resp = client.get(f"/api/research/{sid}/events?since=1")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "COMPLETED"
        assert all(e["event_id"] > 1 for e in body["events"])
        assert len(body["events"]) == 3
    finally:
        routes._ACTIVE_RUNS.pop(sid, None)


@pytest.mark.asyncio
async def test_cancel_endpoint_sets_user_cancelled_reason():
    from api import routes
    from main import app

    sid = "sess-cancel-test-002"
    blocker = asyncio.create_task(asyncio.sleep(60))
    routes._ACTIVE_RUNS[sid] = {
        "session_id": sid,
        "query": "Cancel test",
        "status": "RUNNING",
        "started_at": "2026-12-25T00:00:00Z",
        "seq": 0,
        "events": [],
        "cancellation_reason": None,
        "task": blocker,
    }
    try:
        client = TestClient(app)
        r = client.post(f"/api/research/{sid}/cancel")
        assert r.status_code == 200
        assert r.json()["terminal_reason"] == "USER_CANCELLED"
        assert routes._ACTIVE_RUNS[sid]["cancellation_reason"] == "USER_CANCELLED"
        await asyncio.sleep(0)
        assert blocker.cancelled()
    finally:
        if not blocker.done():
            blocker.cancel()
        routes._ACTIVE_RUNS.pop(sid, None)


@pytest.mark.asyncio
async def test_restart_recovery_and_session_isolation(monkeypatch, tmp_path):
    """Persisted sessions survive reload, and deleting Session B cannot remove Session A's data."""
    from api import routes
    from config import settings
    from db import database
    from models.schemas import SessionRecord
    from services.memory_service import search_memory, store_session_memory
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    # Isolated storage & SQLite DB so we never pollute production data
    storage_file = tmp_path / "sessions.json"
    monkeypatch.setattr(settings, "storage_path", str(storage_file))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    test_db_url = f"sqlite+aiosqlite:///{tmp_path / 'test_iso.db'}"
    test_engine = create_async_engine(test_db_url, echo=False)
    test_session = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database, "async_session", test_session)

    import services.memory_service as mem_mod
    monkeypatch.setattr(mem_mod, "async_session", test_session)
    monkeypatch.setattr(mem_mod, "init_db", database.init_db)
    monkeypatch.setattr(routes, "async_session", test_session)
    monkeypatch.setattr(routes, "init_db", database.init_db)

    await database.init_db()

    rec_a = SessionRecord(id="session-alpha", query="Quantum error correction codes", title="Alpha", report="# Alpha Report", metadata={"project_id": "proj-a"})
    rec_b = SessionRecord(id="session-beta", query="Transformer KV cache quantization", title="Beta", report="# Beta Report", metadata={"project_id": "proj-b"})
    routes.save_sessions([rec_a, rec_b])

    await store_session_memory("session-alpha", {
        "fact_check": {"documents": [{"status": "passed", "url": "https://a.edu", "title": "QEC", "content": "Surface codes suppress logical quantum error rates below threshold significantly."}]},
        "claims": {"verified_claims": []},
    }, project_id="proj-a")
    await store_session_memory("session-beta", {
        "fact_check": {"documents": [{"status": "passed", "url": "https://b.edu", "title": "KVC", "content": "INT4 KV cache quantization reduces transformer serving memory footprint dramatically."}]},
        "claims": {"verified_claims": []},
    }, project_id="proj-b")

    # Simulate restart by re-reading directly from disk
    reloaded = routes.load_sessions()
    assert {s.id for s in reloaded} == {"session-alpha", "session-beta"}

    # Strict isolation: project A search must not return project B memory chunks
    hits_a = await search_memory("transformer quantization", project_id="proj-a")
    assert all(h["session_id"] == "session-alpha" for h in hits_a)
    hits_b = await search_memory("quantum surface codes", project_id="proj-b")
    assert all(h["session_id"] == "session-beta" for h in hits_b)

    # Deleting session B must leave session A intact
    from main import app
    client = TestClient(app)
    del_resp = client.delete("/api/sessions/session-beta")
    assert del_resp.status_code == 200
    assert [s.id for s in routes.load_sessions()] == ["session-alpha"]
    # Session B memory deleted, session A memory preserved
    assert await search_memory("quantization", session_id="session-beta") == []
    assert len(await search_memory("quantum surface codes", session_id="session-alpha")) == 1

    await test_engine.dispose()


# ---------------------------------------------------------------------------
# 4. Export Content Correctness Tests (PDF, DOCX, MD, CSV, JSON, BibTeX)
# ---------------------------------------------------------------------------

def test_all_six_exports_content_correctness():
    import pymupdf
    from docx import Document
    from services.export_service import (
        export_bibtex,
        export_csv,
        export_docx,
        export_json,
        export_markdown,
        export_pdf,
    )

    sample_report = (
        "# Long-Context LLMs vs RAG\n\n"
        "## Executive Summary\n\n"
        "Long-context models improve synthesis, while RAG reduces cost and improves freshness [[S1]].\n\n"
        "| Method | Cost | Freshness |\n"
        "| --- | --- | --- |\n"
        "| RAG | Low | Real-time |\n"
        "| Full Context | High | Static |\n\n"
        "## References\n\n"
        "- [S1] Retrieval-Augmented Generation Survey (https://arxiv.org/abs/2401.00001)\n"
    )
    sample_state = {
        "evidence_graph": {
            "source_nodes": [
                {
                    "id": "src_1",
                    "url": "https://arxiv.org/abs/2401.00001",
                    "domain": "arxiv.org",
                    "title": "Retrieval-Augmented Generation Survey",
                    "source_type": "Academic Paper",
                    "status": "passed",
                    "quality_score": 90.0,
                    "authors": ["Jane Doe", "John Smith"],
                    "publication_year": 2025,
                    "doi": "10.48550/arXiv.2401.00001",
                    "venue": "arXiv",
                }
            ]
        },
        "claims": {
            "verified_claims": [
                {
                    "claim_id": "clm_1",
                    "claim": "RAG lowers inference cost for large corpora.",
                    "verification_status": "supported",
                    "confidence": 0.88,
                    "support_count": 2,
                    "contradiction_count": 0,
                    "source_domain_count": 2,
                    "supporting_sources": ["https://arxiv.org/abs/2401.00001"],
                    "contradicting_sources": [],
                }
            ],
            "conflicts": [],
        },
    }

    # Markdown
    md_bytes, md_mime, _ = export_markdown(sample_report)
    md_text = md_bytes.decode("utf-8")
    assert "text/markdown" in md_mime
    assert "## Executive Summary" in md_text and "https://arxiv.org/abs/2401.00001" in md_text

    # JSON
    js_bytes, _, _ = export_json({"query": "RAG vs LC", "report": sample_report, "artifacts": sample_state})
    js = json.loads(js_bytes.decode("utf-8"))
    assert js["query"] == "RAG vs LC" and js["artifacts"]["claims"]["verified_claims"][0]["claim_id"] == "clm_1"

    # CSV
    csv_bytes, _, _ = export_csv(sample_state)
    rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))
    assert len(rows) == 1
    assert rows[0]["claim_id"] == "clm_1"
    assert rows[0]["verification_status"] == "supported"
    assert "arxiv.org/abs/2401.00001" in rows[0]["supporting_sources"]

    # BibTeX
    bib_bytes, _, _ = export_bibtex(sample_state)
    bib_text = bib_bytes.decode("utf-8")
    assert bib_text.count("{") == bib_text.count("}")
    assert re.search(r"@(article|misc|inproceedings)\{", bib_text)
    assert "Retrieval-Augmented Generation Survey" in bib_text
    assert "10.48550/arXiv.2401.00001" in bib_text
    assert "2025" in bib_text

    # DOCX
    docx_bytes, _, _ = export_docx(sample_report, title="Long-Context LLMs vs RAG")
    doc = Document(io.BytesIO(docx_bytes))
    full_docx_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Long-Context LLMs vs RAG" in full_docx_text
    assert "Executive Summary" in full_docx_text
    assert len(doc.tables) == 1
    assert doc.tables[0].cell(1, 0).text == "RAG"
    assert doc.tables[0].cell(1, 2).text == "Real-time"

    # PDF — verify text content, URLs, headings, and zero Atkinson font warnings
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        pdf_bytes, pdf_mime, _ = export_pdf(sample_report, title="Long-Context LLMs vs RAG")
    assert pdf_mime == "application/pdf"
    assert not any("atkinson" in str(w.message).lower() for w in caught)

    pdf = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    assert len(pdf) >= 1
    pdf_text = "\n".join(page.get_text() for page in pdf)
    assert "Long-Context LLMs vs RAG" in pdf_text
    assert "Executive Summary" in pdf_text
    assert "Full Context" in pdf_text
    assert "arxiv.org/abs/2401.00001" in pdf_text
    fonts = {f[3] for page in pdf for f in page.get_fonts()}
    assert not any("atkinson" in fn.lower() for fn in fonts)
    pdf.close()
