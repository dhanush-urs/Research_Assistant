"""
Phase 4 release-stabilization regression tests for Research OS.

Covers:
- Analyst bounded batching, incremental checkpoint persistence, retry recovery, and partial tracking
- Provider-aware Analyst timeout budget calculation
- Writer finish_reason extraction, truncation detection, targeted continuation, overlap dedup,
  inline citation validation on continued output, and honest incomplete-section degradation
- Adaptive provider scheduling (429 backoff scaling, success decay, Gemini quota window)
"""

import asyncio
import json
import pathlib
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


# ---------------------------------------------------------------------------
# 1. Analyst bounded batching, checkpoints & provider-aware budget
# ---------------------------------------------------------------------------

def test_analyst_provider_aware_budget(monkeypatch):
    from agents import analyst_plugin

    monkeypatch.setattr(analyst_plugin.model_router, "get_health_snapshot", lambda: {"nvidia": {"avg_latency_ms": 30000.0}})
    assert analyst_plugin._compute_batch_timeout() == pytest.approx(125.0)

    monkeypatch.setattr(analyst_plugin.model_router, "get_health_snapshot", lambda: {"nvidia": {"avg_latency_ms": 100000.0}})
    assert analyst_plugin._compute_batch_timeout() == 180.0  # capped

    monkeypatch.setattr(analyst_plugin.model_router, "get_health_snapshot", lambda: {})
    assert analyst_plugin._compute_batch_timeout() == 120.0  # default


@pytest.mark.asyncio
async def test_analyst_batched_checkpoints_and_retry(monkeypatch, tmp_path):
    from agents.analyst_plugin import run_analyst
    from config import settings
    from models.schemas import ConsensusFinding, ConsensusOutput

    monkeypatch.setattr(settings, "data_dir", str(tmp_path))

    findings = [
        ConsensusFinding(
            finding=f"Finding number {i} on developer productivity.",
            confidence=75.0,
            confidence_explanation="Multi-source corroboration",
            supporting_sources=["https://a.edu", "https://b.edu"],
            contradicting_sources=[],
            supporting_claims=[f"Claim {i}"],
        )
        for i in range(7)
    ]
    consensus = ConsensusOutput(consensus_findings=findings, emerging_findings=[], disputed_findings=[], total_findings=7)

    call_count = 0

    async def _fake_ainvoke(messages):
        nonlocal call_count
        call_count += 1
        # Simulate one transient timeout on first attempt, then clean JSON
        if call_count == 1:
            raise asyncio.TimeoutError("transient slow call")
        return MagicMock(content=json.dumps({
            "emerging_trends": [f"Trend batch {call_count}"],
            "research_gaps": [f"Gap batch {call_count}"],
            "unique_insights": [f"Insight batch {call_count}"],
            "future_predictions": [],
            "high_confidence_conclusions": [f"Conclusion batch {call_count}"],
        }))

    mock_llm = MagicMock()
    mock_llm.ainvoke = _fake_ainvoke

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("agents.analyst_plugin.asyncio.sleep", AsyncMock())
        out = await run_analyst(None, consensus, lambda *a, **kw: None, session_id="analyst-chk-test", batch_size=5, llm=mock_llm)

    # 2 batches (5 + 2), 1 transient retry -> 3 calls total -> NOT partial!
    assert call_count == 3
    assert out.is_partial is False
    assert len(out.consensus_findings) == 7
    assert len(out.emerging_trends) == 2

    ckpt = tmp_path / "research_runs" / "analyst-chk-test" / "analyst_checkpoint.json"
    assert ckpt.exists()
    data = json.loads(ckpt.read_text(encoding="utf-8"))
    assert data["completed_batches"] == 2
    assert data["total_batches"] == 2
    assert data["failed_batches"] == 0


# ---------------------------------------------------------------------------
# 2. Writer finish_reason detection, continuation & citation validation
# ---------------------------------------------------------------------------

def test_extract_finish_reason_and_truncation_detector():
    from agents.writer_plugin import _is_truncated_section, _merge_continuation
    from providers.openai_compat import extract_finish_reason

    fake_msg = MagicMock()
    fake_msg.response_metadata = {"finish_reason": "length"}
    fake_msg.additional_kwargs = {}
    assert extract_finish_reason(fake_msg) == "length"

    assert _is_truncated_section("unreviewed AI code showed defect rates 22% higher in a 2025 study of 200 organizations") is True
    assert _is_truncated_section("Findings hold across benchmarks [[S1]][[S2]].") is False
    assert _is_truncated_section("| RAG | Low | Real-time |") is False

    merged = _merge_continuation(
        "AI code showed defect rates 22% higher in 200 organizations",
        "in 200 organizations across enterprise teams [[S1]].",
    )
    assert merged == "AI code showed defect rates 22% higher in 200 organizations across enterprise teams [[S1]]."


@pytest.mark.asyncio
async def test_writer_continues_truncated_section_and_strips_bad_citations():
    from agents.writer_plugin import _generate_section
    from models.schemas import SourceNode
    from services.citation_engine import CitationEngine

    engine = CitationEngine([
        SourceNode(
            id="s1", url="https://arxiv.org/abs/2501.00001", domain="arxiv.org",
            title="Real Study", source_type="Academic", quality_score=90.0, status="passed",
        )
    ], passed_only=True)

    part1 = MagicMock(content="Unreviewed AI code showed higher defects in a 2025 study of 200 organizations", finish_reason="length")
    part2 = MagicMock(content="evaluated over six months [[S1]] [[S99]].", finish_reason="stop")

    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(side_effect=[part1, part2])

    md, degraded = await _generate_section(
        title="Detailed Findings",
        prompt="Write detailed findings.",
        claim_count=5,
        source_count=1,
        emit_cb=lambda *a, **kw: None,
        llm=mock_llm,
        citation_engine=engine,
    )

    assert degraded is False
    assert mock_llm.ainvoke.await_count == 2
    assert "evaluated over six months [[S1]]." in md or "[[S1]]" in md
    assert "[[S99]]" not in md  # invalid citation stripped from continued output!


@pytest.mark.asyncio
async def test_writer_marks_degraded_if_still_incomplete_after_continuations():
    from agents.writer_plugin import _generate_section

    still_cut = MagicMock(content="This sentence never finishes properly and keeps going", finish_reason="length")
    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(return_value=still_cut)

    _md, degraded = await _generate_section(
        title="Detailed Findings",
        prompt="Write findings.",
        claim_count=1,
        source_count=1,
        emit_cb=lambda *a, **kw: None,
        llm=mock_llm,
        max_continuations=2,
    )
    assert degraded is True
    assert mock_llm.ainvoke.await_count == 3  # 1 initial + 2 targeted continuations


# ---------------------------------------------------------------------------
# 3. Adaptive provider scheduling (429 backoff + success decay + Gemini quota)
# ---------------------------------------------------------------------------

def test_adaptive_provider_delay_scales_on_429_and_decays_on_success():
    from routing.model_router import ModelRouter

    r = ModelRouter()
    assert "gemini" in r._provider_quotas
    base = r._provider_quotas["gemini"]["min_delay"]

    # Record mock provider so health dict exists
    r.register_provider("gemini", MagicMock())
    r._record_provider_failure("gemini", RuntimeError("429 rate limit"), is_rate_limit=True, cooldown_seconds=15.0)
    scaled = r._get_window("gemini")["adaptive_delay"]
    assert scaled == pytest.approx(min(12.0, base * 1.5))

    r._record_provider_success("gemini", latency_ms=200, usage={"total_tokens": 50})
    decayed = r._get_window("gemini")["adaptive_delay"]
    assert base <= decayed < scaled
