"""
Focused regression tests for Research OS v1.0.0 release-blocking fixes:
1. Empty reasoning output detection (<think>-only / whitespace) -> retry + alternate provider failover in ModelRouter
2. Writer empty-output retry, alternate profile recovery (degraded=False), and deterministic evidence-grounded fallback
3. Removal of unsupported fabricated statistics/quotes/rows from main report (preserved ONLY in audit log)
4. Bare-number token follow-up matching (Q1 v5 "rated at 128,000 tokens, cleared it only up to 64,000.")
5. Leading non-entity verb stripping without weakening real entity-hallucination detection (Q4 v5 "Choose MiniMax Code")
6. Section backfill when removal empties a required section
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.writer_plugin import _build_deterministic_section, _ensure_non_empty_sections, _generate_section, run_writer
from models.schemas import (
    AnalystOutput,
    ClaimNode,
    ConsensusOutput,
    Edge,
    EvidenceGraphOutput,
    ExtractedDocument,
    FactCheckOutput,
    PlannerOutput,
    SearchOutput,
    SourceNode,
)
from providers.openai_compat import MockAIMessage
from routing.model_router import ModelRouter
from services.citation_engine import CitationEngine
from services.citation_entailment import (
    ClaimEvidenceRecord,
    audit_and_repair_citations,
    build_accepted_docs_by_ref,
)
from utils.validators import find_unmatched_entities


@pytest.mark.asyncio
async def test_model_router_fails_over_on_empty_reasoning_output():
    router = ModelRouter()

    p_primary = MagicMock()
    p_primary.default_model = "reasoning-empty"
    p_primary.generate = AsyncMock(return_value=MockAIMessage(content="<think>long reasoning only</think>   ", finish_reason="length"))

    p_alt = MagicMock()
    p_alt.default_model = "alt-working"
    p_alt.generate = AsyncMock(return_value=MockAIMessage(content="Complete synthesized answer.", finish_reason="stop"))

    router.register_provider("nvidia", p_primary)
    router.register_provider("nvidia_super", p_alt)

    with patch("routing.model_router.asyncio.sleep", AsyncMock()):
        res = await router.generate("WRITER_FACTUAL", [{"role": "user", "content": "Write section."}], max_retries=2)

    assert res.content == "Complete synthesized answer."
    assert p_primary.generate.await_count == 2  # bounded retry on primary before failover
    assert p_alt.generate.await_count == 1
    snap = router.get_health_snapshot()
    assert snap["nvidia"]["total_failures"] >= 1
    assert snap["nvidia_super"]["total_successes"] == 1


@pytest.mark.asyncio
async def test_writer_recovers_via_alternate_profile_and_deterministic_fallback():
    engine = CitationEngine([
        SourceNode(id="s1", url="https://arxiv.org/abs/2501.0001", domain="arxiv.org", title="Paper A", source_type="Academic", quality_score=90.0, status="passed")
    ], passed_only=True)
    rec = ClaimEvidenceRecord(
        claim_ref="C1",
        claim_id="c1",
        text="RAG reduced latency by 30% on enterprise search.",
        exact_quote="In production evaluation, RAG reduced latency by 30% on enterprise search.",
        verification_status="supported",
        confidence=88.0,
        supporting_refs=[1],
    )

    # Case 1: Primary returns empty <think>-only twice, alternate FAST_EXTRACTION succeeds -> degraded=False!
    primary_mock = MagicMock()
    primary_mock.ainvoke = AsyncMock(return_value=MockAIMessage(content="<think>ran out</think>", finish_reason="length"))
    alt_mock = MagicMock()
    alt_mock.ainvoke = AsyncMock(return_value=MockAIMessage(content="RAG reduced latency by 30% on enterprise search [[S1]].", finish_reason="stop"))

    def _get_llm(profile, temperature=0.0):
        return primary_mock if profile == "WRITER_FACTUAL" else alt_mock

    with patch("agents.writer_plugin.get_llm", side_effect=_get_llm), \
         patch("agents.writer_plugin.asyncio.sleep", AsyncMock()):
        md, degraded = await _generate_section(
            title="Comparative Analysis",
            prompt="Write table.",
            claim_count=1,
            source_count=1,
            emit_cb=lambda *a, **kw: None,
            task_profile="WRITER_FACTUAL",
            citation_engine=engine,
            fallback_builder=lambda: _build_deterministic_section("Comparative Analysis", [rec], citation_engine=engine),
        )
    assert degraded is False
    assert "30%" in md and "[[S1]]" in md
    assert primary_mock.ainvoke.await_count == 2
    assert alt_mock.ainvoke.await_count == 1

    # Case 2: All profiles fail -> meaningful deterministic evidence-grounded table (NOT error stub!), degraded=True honestly
    fail_mock = MagicMock()
    fail_mock.ainvoke = AsyncMock(side_effect=ValueError("Empty section output"))
    with patch("agents.writer_plugin.get_llm", return_value=fail_mock), \
         patch("agents.writer_plugin.asyncio.sleep", AsyncMock()):
        md_fb, degraded_fb = await _generate_section(
            title="Comparative Analysis",
            prompt="Write table.",
            claim_count=1,
            source_count=1,
            emit_cb=lambda *a, **kw: None,
            task_profile="WRITER_FACTUAL",
            citation_engine=engine,
            fallback_builder=lambda: _build_deterministic_section("Comparative Analysis", [rec], citation_engine=engine),
        )
    assert degraded_fb is True
    assert "could not be synthesized" not in md_fb
    assert "| Claim / Dimension | Verified Evidence | Source(s) |" in md_fb
    assert "RAG reduced latency by 30%" in md_fb and "[[S1]]" in md_fb


def test_remove_unsupported_table_rows_and_sentences_audit_log_only():
    s1 = SourceNode(id="s1", url="https://example.edu/s1", domain="example.edu", title="Study 1", source_type="Academic", quality_score=90.0, status="passed")
    engine = CitationEngine([s1], passed_only=True)
    fc = FactCheckOutput(
        documents=[ExtractedDocument(
            title="Study 1", url="https://example.edu/s1",
            content="AI tools reduced development time by 22-38% across project scales.",
            publication_date="2025-01-01", source_type="Academic", word_count=10,
            extraction_status="success", domain="example.edu", quality_score=90, status="passed",
        )],
        conflicts=[], duplicates_removed=0, average_quality_score=90.0,
    )
    docs_by_ref = build_accepted_docs_by_ref(engine, fc)

    body = (
        "## Comparative Analysis\n\n"
        "| Dimension | Finding | Source(s) |\n"
        "|---|---|---|\n"
        "| Development time | AI tools reduced development time by 22–38% [[S1]] | [[S1]] |\n"
        "| Code quality | Defect density decreased by 15–29% [[S1]] | [[S1]] |\n"
        "| Throughput | Feature delivery rose by 31–47% [[S1]] | [[S1]] |\n\n"
        "AI tools improved morale by 99.5% globally [[S1]]. Real speedup was 22–38% [[S1]].\n"
    )
    repaired, stats = audit_and_repair_citations(body, engine, [], accepted_docs_by_ref=docs_by_ref, remove_unsupported=True)

    # Fabricated stats removed from main report completely!
    assert "15–29%" not in repaired
    assert "31–47%" not in repaired
    assert "99.5%" not in repaired
    # Verified rows & sentences preserved cleanly
    assert "22–38%" in repaired
    assert "| Development time |" in repaired
    # Audit log preserves all 3 removed items
    assert stats["unsupported_removed"] == 3
    removed_text = " ".join(r["text"] for r in stats["removed_unsupported"])
    assert "15–29%" in removed_text
    assert "31–47%" in removed_text
    assert "99.5%" in removed_text


def test_bare_token_followup_matches_q1_64000_without_false_mismatch():
    s6 = SourceNode(id="s6", url="https://example.org/ruler", domain="example.org", title="RULER Review", source_type="Academic", quality_score=90.0, status="passed")
    engine = CitationEngine([s6], passed_only=True)
    fc = FactCheckOutput(
        documents=[ExtractedDocument(
            title="RULER Review", url="https://example.org/ruler",
            content="GPT-4, rated at 128,000 tokens, cleared it only up to 64,000. On unrelated note, page count was 12,345.",
            publication_date="2025-01-01", source_type="Academic", word_count=18,
            extraction_status="success", domain="example.org", quality_score=90, status="passed",
        )],
        conflicts=[], duplicates_removed=0, average_quality_score=90.0,
    )
    docs_by_ref = build_accepted_docs_by_ref(engine, fc)

    ok_text = "GPT-4, rated at 128,000 tokens, cleared benchmarks only up to 64,000 tokens [[S1]]."
    repaired_ok, st_ok = audit_and_repair_citations(ok_text, engine, [], accepted_docs_by_ref=docs_by_ref, remove_unsupported=True)
    assert "64,000 tokens" in repaired_ok
    assert st_ok["numbers_verified"] == 2
    assert st_ok["unsupported_removed"] == 0

    # Unrelated bare number with NO "token" context nearby MUST still be rejected (check separate doc without "token")
    s7 = SourceNode(id="s7", url="https://example.org/other", domain="example.org", title="Other", source_type="Academic", quality_score=80.0, status="passed")
    eng2 = CitationEngine([s7], passed_only=True)
    fc2 = FactCheckOutput(
        documents=[ExtractedDocument(
            title="Other", url="https://example.org/other",
            content="Repository contained 64,000 commits across ten years.",
            publication_date="2025-01-01", source_type="Academic", word_count=7,
            extraction_status="success", domain="example.org", quality_score=80, status="passed",
        )],
        conflicts=[], duplicates_removed=0, average_quality_score=80.0,
    )
    rep_bad, st_bad = audit_and_repair_citations(
        "The model cleared 64,000 tokens [[S1]].", eng2, [], accepted_docs_by_ref=build_accepted_docs_by_ref(eng2, fc2), remove_unsupported=True
    )
    assert "64,000 tokens" not in rep_bad
    assert st_bad["unsupported_removed"] == 1


def test_find_unmatched_entities_strips_leading_directive_without_weakening():
    corpus = (
        "Determine whether AI-assisted software development improves productivity. "
        "Engineered across all three layers, MiniMax Code stands on the Pareto frontier."
    )
    report = (
        "Choose AI-assisted tooling for prototyping. "
        "Choose MiniMax Code for cost-sensitive workflows. "
        "Choose FakeLab Turbo for instant deployment."
    )
    unmatched = find_unmatched_entities(report, corpus)
    low = {u.lower() for u in unmatched}
    assert "choose ai-assisted" not in low
    assert "choose minimax code" not in low
    assert "minimax code" not in low
    assert "fakelab turbo" in low  # genuinely fabricated entity MUST still be caught!


def test_ensure_non_empty_sections_backfills_emptied_section():
    body = "# Report\n\n## Executive Summary\n\n\n## Conclusion\n\nFinal point [[S1]].\n"
    filled, names = _ensure_non_empty_sections(
        body, {"Executive Summary": lambda: "Verified summary from accepted sources [[S1]]."}
    )
    assert names == ["Executive Summary"]
    assert "Verified summary from accepted sources [[S1]]." in filled
    assert "Final point [[S1]]." in filled


@pytest.mark.asyncio
@patch("agents.writer_plugin.validate_report_combined", new_callable=AsyncMock)
@patch("agents.writer_plugin._generate_section", new_callable=AsyncMock)
async def test_run_writer_audit_log_preserves_removed_fabricated_stats(mock_gen, mock_val):
    mock_val.return_value = (True, 0.0, [], False, [])
    mock_gen.return_value = (
        "## Executive Summary\n\nAI tools reduced time by 22–38% [[S1]]. Fake gain was 88.8% [[S1]].\n\n",
        False,
    )
    s1 = SourceNode(id="s1", url="https://example.edu/s1", domain="example.edu", title="Study 1", source_type="Academic", quality_score=90.0, status="passed")
    doc = ExtractedDocument(
        title="Study 1", url="https://example.edu/s1",
        content="AI tools reduced time by 22-38%.",
        publication_date="2025-01-01", source_type="Academic", word_count=7,
        extraction_status="success", domain="example.edu", quality_score=90, status="passed",
    )
    graph = EvidenceGraphOutput(
        source_nodes=[s1, s1.model_copy(update={"id": "s2", "url": "https://example.edu/s2"}), s1.model_copy(update={"id": "s3", "url": "https://example.edu/s3"})],
        claim_nodes=[ClaimNode(id="c1", text="AI tools reduced time by 22-38%.", subject="AI", verification_status="supported", confidence=85.0)],
        entity_nodes=[], topic_nodes=[],
        edges=[Edge(source_id="s1", target_id="c1", relationship="SUPPORTS")],
    )
    fc = FactCheckOutput(documents=[doc], conflicts=[], duplicates_removed=0, average_quality_score=90.0)
    planner = PlannerOutput(research_goal="AI coding productivity", tasks=[])
    analyst = AnalystOutput(
        consensus_findings=[], conflicting_findings=[], emerging_trends=[], research_gaps=["More RCTs needed"],
        unique_insights=[], future_predictions=[], high_confidence_conclusions=[], average_confidence=85.0,
    )
    consensus = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)
    report = await run_writer(planner, SearchOutput(sources=[]), fc, analyst, consensus, graph)

    main_body, integrity_part = report.split("## Integrity Report", 1)
    assert "88.8%" not in main_body
    assert "22–38%" in main_body
    assert "### Removed Unsupported Claims / Statistics (Audit Log)" in integrity_part
    assert "88.8%" in integrity_part
    assert "**Writer Status:** completed\n" in integrity_part
