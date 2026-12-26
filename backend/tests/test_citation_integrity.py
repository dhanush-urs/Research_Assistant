"""
Focused regression tests for Research OS v1.0.0 citation-integrity & entailment engine.

Covers:
- Removal of arbitrary 15-source cap with relevance-based retrieval + token-aware batching
- Claim-level provenance indexing (exact quotes, per-ref quotes, zero rejected-source leaks)
- Spurious cluster-bundled tag pruning and statistic re-attribution (Q4 19%-slower regression)
- Scaled token quantity normalization (500K <-> 500,000, 1.1M <-> Tokens 400k-1.1M)
- Verbatim quotation verification, re-attribution, and fabricated-quote flagging
- Unsupported statistic qualification (never fabricates citations)
- Numerical direction / polarity inversion detection and contradicted-claim context caveats
- Multi-clause independent inline citation auditing
- Full run_writer integration (Evidence Appendix [C#] passages, N/N exposure, Integrity Report)
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.writer_plugin import WriterAgent, run_writer
from core.agent_plugin import AgentInput, PluginConfig
from models.schemas import (
    AnalystOutput,
    ClaimExtractionOutput,
    ClaimNode,
    ClaimVerificationOutput,
    ConsensusFinding,
    ConsensusOutput,
    Edge,
    EvidenceGraphOutput,
    EvidenceMatch,
    ExtractedDocument,
    FactCheckOutput,
    PlannerOutput,
    SearchOutput,
    SourceNode,
    StructuredClaim,
)
from services.citation_engine import CitationEngine
from services.citation_entailment import (
    audit_and_repair_citations,
    build_accepted_docs_by_ref,
    build_claim_evidence_index,
    compute_uncovered_refs,
    format_traceable_evidence_appendix,
    retrieve_relevant_evidence,
)


def _make_source(idx: int, title: str, domain: str = "example.edu", status: str = "passed", score: float = 80.0) -> SourceNode:
    return SourceNode(
        id=f"src_{idx}",
        url=f"https://{domain}/paper-{idx}",
        domain=domain,
        title=title,
        source_type="Academic",
        quality_score=score,
        status=status,
    )


def _make_doc(idx: int, title: str, content: str, domain: str = "example.edu", status: str = "passed") -> ExtractedDocument:
    return ExtractedDocument(
        title=title,
        url=f"https://{domain}/paper-{idx}",
        content=content,
        publication_date="2025-01-01",
        source_type="Academic",
        word_count=len(content.split()),
        extraction_status="success",
        domain=domain,
        quality_score=80,
        status=status,
    )


def test_retrieval_exceeds_15_source_cap_and_tracks_coverage():
    sources = [_make_source(i, f"General software topic study {i}", score=90.0 - i * 0.5) for i in range(1, 21)]
    sources.append(_make_source(21, "State-space Mamba long-context retrieval benchmark", domain="arxiv.org", score=55.0))
    sources.append(_make_source(22, "KV cache compression latency for 500K token contexts", domain="arxiv.org", score=50.0))

    engine = CitationEngine(sources, passed_only=True)
    # Sources 21 and 22 have the lowest quality scores, so they sit beyond index 15!
    assert len(engine.sources) == 22

    claims = [
        ClaimNode(id="c_mamba", text="Mamba reduces memory overhead for long-context retrieval.", subject="Mamba", verification_status="supported", confidence=88.0),
        ClaimNode(id="c_kv", text="KV cache compression lowers latency on 500K token contexts.", subject="KV cache", verification_status="supported", confidence=84.0),
    ]
    edges = [
        Edge(source_id="src_21", target_id="c_mamba", relationship="SUPPORTS"),
        Edge(source_id="src_22", target_id="c_kv", relationship="SUPPORTS"),
    ]
    graph = EvidenceGraphOutput(source_nodes=sources, claim_nodes=claims, entity_nodes=[], topic_nodes=[], edges=edges)
    records = build_claim_evidence_index(graph, engine)

    brief, exposed_refs, exposed_claims = retrieve_relevant_evidence(
        "Compare Mamba state-space models and KV cache compression latency",
        records,
        engine,
        max_tokens=900,
    )
    assert 21 in exposed_refs
    assert 22 in exposed_refs
    assert "[[S21]]" in brief
    assert "[[S22]]" in brief
    assert len(exposed_claims) == 2
    assert len(brief) // 4 <= 1200  # token budget respected

    # Ensure overflow helper catches any uncovered refs and packs them cleanly
    uncovered = compute_uncovered_refs(22, set(exposed_refs))
    if uncovered:
        extra_brief, extra_refs, _ = retrieve_relevant_evidence(
            "general software topic", records, engine, max_tokens=2000, ensure_refs=uncovered
        )
        assert set(uncovered).issubset(set(exposed_refs) | set(extra_refs))
        assert "[[S" in extra_brief


def test_claim_index_preserves_quotes_and_excludes_rejected_sources():
    s1 = _make_source(1, "Accepted Study", status="passed", score=85.0)
    s_rej = _make_source(2, "Rejected Blog", domain="spam.invalid", status="rejected", score=20.0)
    engine = CitationEngine([s1, s_rej], passed_only=True)
    assert len(engine.sources) == 1

    graph = EvidenceGraphOutput(
        source_nodes=[s1, s_rej],
        claim_nodes=[ClaimNode(id="c1", text="AI tools slowed senior developers by 19%.", subject="METR", verification_status="supported", confidence=86.0)],
        entity_nodes=[],
        topic_nodes=[],
        edges=[
            Edge(source_id="src_1", target_id="c1", relationship="SUPPORTS"),
            Edge(source_id="src_2", target_id="c1", relationship="SUPPORTS"),
        ],
    )
    fc = FactCheckOutput(
        documents=[
            _make_doc(1, "Accepted Study", "In our RCT, senior developers took 19% longer to resolve issues on mature open-source repositories.", status="passed"),
            _make_doc(2, "Rejected Blog", "Totally fabricated claim about 99% speedup.", domain="spam.invalid", status="rejected"),
        ],
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=85.0,
    )
    ec = ClaimExtractionOutput(
        claims=[
            StructuredClaim(
                atomic_statement="AI tools slowed senior developers by 19%.",
                exact_quote="senior developers took 19% longer to resolve issues on mature open-source repositories.",
                source_id="https://example.edu/paper-1",
            ),
            StructuredClaim(
                atomic_statement="AI tools slowed senior developers by 19%.",
                exact_quote="Totally fabricated claim about 99% speedup.",
                source_id="https://spam.invalid/paper-2",
            ),
        ],
        total_extracted=2,
    )
    records = build_claim_evidence_index(graph, engine, fc_out=fc, extracted_claims_out=ec)
    assert len(records) == 1
    assert records[0].supporting_refs == [1]
    assert "99%" not in records[0].exact_quote
    assert 1 in records[0].quotes_by_ref
    appendix = format_traceable_evidence_appendix(records, engine)
    assert "### [C1]" in appendix
    assert "Supporting Passage [S1]:" in appendix
    assert "19% longer" in appendix


def test_q4_misattribution_prunes_bundled_tags_and_reattributes_19_percent():
    s1 = _make_source(1, "Generic Productivity Survey", score=95.0)
    s2 = _make_source(2, "Enterprise Adoption Report", score=90.0)
    s3 = _make_source(3, "METR 2025 RCT", domain="metr.org", score=80.0)
    engine = CitationEngine([s1, s2, s3], passed_only=True)
    # Order by quality: S1=s1, S2=s2, S3=s3
    fc = FactCheckOutput(
        documents=[
            _make_doc(1, "Generic Productivity Survey", "Surveys examine qualitative workflow satisfaction and onboarding attitudes across enterprises."),
            _make_doc(2, "Enterprise Adoption Report", "Adoption varies widely across teams with leadership governance determining rollout speed."),
            _make_doc(3, "METR 2025 RCT", "The randomized controlled trial found experienced developers completed issues 19% slower on large open-source repositories.", domain="metr.org"),
        ],
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=88.0,
    )
    graph = EvidenceGraphOutput(
        source_nodes=[s1, s2, s3],
        claim_nodes=[ClaimNode(id="c_metr", text="Experienced developers completed issues 19% slower on large open-source repositories.", subject="METR", verification_status="supported", confidence=90.0)],
        entity_nodes=[],
        topic_nodes=[],
        edges=[Edge(source_id="src_3", target_id="c_metr", relationship="SUPPORTS")],
    )
    docs_by_ref = build_accepted_docs_by_ref(engine, fc)
    records = build_claim_evidence_index(graph, engine, fc_out=fc, accepted_docs_by_ref=docs_by_ref)

    text = "Experienced developers completed issues 19% slower on large open-source repositories [[S1]] [[S2]]."
    repaired, stats = audit_and_repair_citations(text, engine, records, accepted_docs_by_ref=docs_by_ref)

    assert "[[S3]]" in repaired
    assert "[[S1]]" not in repaired
    assert "[[S2]]" not in repaired
    assert stats["citations_reattributed"] >= 1
    assert stats["spurious_tags_pruned"] == 2
    assert stats["numbers_verified"] == 1
    assert stats["number_entailment_rate"] == 100.0


def test_unsupported_statistic_is_qualified_never_fabricated():
    s1 = _make_source(1, "RAG Survey", score=90.0)
    engine = CitationEngine([s1], passed_only=True)
    fc = FactCheckOutput(
        documents=[_make_doc(1, "RAG Survey", "Retrieval-augmented generation reduces hallucinations on knowledge-intensive tasks.")],
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=90.0,
    )
    graph = EvidenceGraphOutput(source_nodes=[s1], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
    docs_by_ref = build_accepted_docs_by_ref(engine, fc)

    text = "RAG produces a 73.4% reduction in enterprise cloud spend."
    # Qualification mode preserves note without fabricating a citation
    repaired_q, stats_q = audit_and_repair_citations(text, engine, [], accepted_docs_by_ref=docs_by_ref, remove_unsupported=False)
    assert "[[S1]]" not in repaired_q  # never fabricated a citation!
    assert "statistic unverified in accepted evidence" in repaired_q
    assert stats_q["numbers_unverified"] == 1
    assert stats_q["unsupported_qualified"] == 1

    # Default removal mode removes unsupported stat from main report and records it ONLY in audit log
    repaired_rm, stats_rm = audit_and_repair_citations(text, engine, [], accepted_docs_by_ref=docs_by_ref)
    assert "73.4%" not in repaired_rm
    assert stats_rm["unsupported_removed"] == 1
    assert "73.4%" in stats_rm["removed_unsupported"][0]["text"]


def test_scaled_token_variants_and_clause_local_citations():
    s1 = _make_source(1, "Long Context Cost Analysis", score=90.0)
    s2 = _make_source(2, "Dead Zone Recall Benchmark", score=85.0)
    engine = CitationEngine([s1, s2], passed_only=True)
    fc = FactCheckOutput(
        documents=[
            _make_doc(1, "Long Context Cost Analysis", "Once the knowledge corpus exceeds 500,000 tokens, hybrid RAG cuts query cost."),
            _make_doc(2, "Dead Zone Recall Benchmark", "Middle region [Tokens 400k-1.1M: 72% Recall] degrades multi-hop retrieval."),
        ],
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=87.0,
    )
    graph = EvidenceGraphOutput(source_nodes=[s1, s2], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
    docs_by_ref = build_accepted_docs_by_ref(engine, fc)

    text = "Corpora above 500K tokens favor hybrid RAG [[S1]]; middle recall around 1.1M tokens hits 72% [[S2]]."
    repaired, stats = audit_and_repair_citations(text, engine, [], accepted_docs_by_ref=docs_by_ref)

    assert "[[S1]]" in repaired
    assert "[[S2]]" in repaired
    assert "unverified" not in repaired
    assert stats["numbers_checked"] == 3
    assert stats["numbers_verified"] == 3


def test_quotation_verification_reattribution_and_fabrication_flag():
    s1 = _make_source(1, "Paper One", score=90.0)
    s2 = _make_source(2, "Paper Two", score=85.0)
    engine = CitationEngine([s1, s2], passed_only=True)
    fc = FactCheckOutput(
        documents=[
            _make_doc(1, "Paper One", "Unrelated introduction discussing database sharding techniques."),
            _make_doc(2, "Paper Two", 'As noted in the field trial, "long-context prompts still exhibit severe middle-region recall degradation" on real archives.'),
        ],
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=87.0,
    )
    graph = EvidenceGraphOutput(source_nodes=[s1, s2], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[])
    docs_by_ref = build_accepted_docs_by_ref(engine, fc)

    # Quote exists in S2, misattributed to S1
    repaired_re, st_re = audit_and_repair_citations(
        'Reviewers observe "long-context prompts still exhibit severe middle-region recall degradation" [[S1]].',
        engine, [], accepted_docs_by_ref=docs_by_ref,
    )
    assert "[[S2]]" in repaired_re
    assert st_re["quotes_verified"] == 1
    assert st_re["citations_reattributed"] >= 1

    # Fabricated quote absent from all accepted sources: removed by default, flagged when remove_unsupported=False
    bad_q = 'One study allegedly claims "developers achieved miraculous tenfold productivity overnight everywhere" [[S1]].'
    repaired_bad_q, st_bad_q = audit_and_repair_citations(
        bad_q, engine, [], accepted_docs_by_ref=docs_by_ref, remove_unsupported=False,
    )
    assert "quote unverified verbatim" in repaired_bad_q
    assert st_bad_q["quotes_unverified"] == 1

    repaired_bad_rm, st_bad_rm = audit_and_repair_citations(
        bad_q, engine, [], accepted_docs_by_ref=docs_by_ref,
    )
    assert "miraculous tenfold" not in repaired_bad_rm
    assert st_bad_rm["unsupported_removed"] == 1


def test_polarity_inversion_and_contradicted_claim_caveat():
    s1 = _make_source(1, "METR Study", score=90.0)
    engine = CitationEngine([s1], passed_only=True)
    fc = FactCheckOutput(
        documents=[_make_doc(1, "METR Study", "Experienced developers completed issues 19% slower using AI assistants on mature repositories.")],
        conflicts=[],
        duplicates_removed=0,
        average_quality_score=90.0,
    )
    graph = EvidenceGraphOutput(
        source_nodes=[s1],
        claim_nodes=[ClaimNode(id="c1", text="AI-assisted software development does not improve developer productivity uniformly.", subject="AI", verification_status="contradicted", confidence=60.0)],
        entity_nodes=[],
        topic_nodes=[],
        edges=[Edge(source_id="src_1", target_id="c1", relationship="CONTRADICTS")],
    )
    docs_by_ref = build_accepted_docs_by_ref(engine, fc)
    records = build_claim_evidence_index(graph, engine, fc_out=fc, accepted_docs_by_ref=docs_by_ref)

    rep_pol, st_pol = audit_and_repair_citations(
        "Experienced developers completed issues 19% faster using AI assistants [[S1]].",
        engine, records, accepted_docs_by_ref=docs_by_ref,
    )
    assert "context caveat: source direction differs" in rep_pol
    assert st_pol["context_warnings"] >= 1

    rep_abs, st_abs = audit_and_repair_citations(
        "AI-assisted software development consistently improves developer productivity across teams [[S1]].",
        engine, records, accepted_docs_by_ref=docs_by_ref,
    )
    assert "context caveat: linked evidence is mixed or contradicted" in rep_abs
    assert st_abs["context_warnings"] >= 1


@pytest.mark.asyncio
@patch("agents.writer_plugin.validate_report_combined", new_callable=AsyncMock)
@patch("agents.writer_plugin._generate_section", new_callable=AsyncMock)
async def test_writer_agent_passes_extracted_claims_and_emits_entailment_report(mock_gen, mock_val):
    mock_val.return_value = (True, 0.0, [], False, [])
    mock_gen.return_value = ("## Executive Summary\n\nSenior developers completed tasks 19% slower [[S1]].\n\n", False)

    sources = [_make_source(i, f"Evidence Study {i}", score=90.0 - i) for i in range(1, 21)]
    docs = [
        _make_doc(i, f"Evidence Study {i}", "Senior developers completed tasks 19% slower on large repos." if i == 1 else f"Supporting background document number {i} on software testing.")
        for i in range(1, 21)
    ]
    claims = [ClaimNode(id="c1", text="Senior developers completed tasks 19% slower.", subject="METR", verification_status="supported", confidence=88.0)]
    edges = [Edge(source_id="src_1", target_id="c1", relationship="SUPPORTS")]
    graph = EvidenceGraphOutput(source_nodes=sources, claim_nodes=claims, entity_nodes=[], topic_nodes=[], edges=edges)
    fc = FactCheckOutput(documents=docs, conflicts=[], duplicates_removed=0, average_quality_score=80.0)
    ec = ClaimExtractionOutput(
        claims=[StructuredClaim(
            atomic_statement="Senior developers completed tasks 19% slower.",
            exact_quote="Senior developers completed tasks 19% slower on large repos.",
            source_id="https://example.edu/paper-1",
        )],
        total_extracted=1,
    )
    vc = ClaimVerificationOutput(
        verified_claims=[EvidenceMatch(
            claim="Senior developers completed tasks 19% slower.",
            supporting_sources=["https://example.edu/paper-1"],
            confidence=88.0,
            verification_status="supported",
        )],
        conflicts=[],
        total_rejected=0,
    )
    planner = PlannerOutput(research_goal="AI coding productivity", tasks=[])
    search_out = SearchOutput(sources=[], filtered_count=0, duration=0)
    consensus = ConsensusOutput(
        consensus_findings=[ConsensusFinding(finding="Mixed productivity effects.", confidence=75.0, confidence_explanation="RCT evidence", supporting_sources=["https://example.edu/paper-1"], contradicting_sources=[], supporting_claims=[])],
        emerging_findings=[], disputed_findings=[], total_findings=1,
    )
    analyst = AnalystOutput(
        consensus_findings=[], conflicting_findings=[], emerging_trends=[], research_gaps=[],
        unique_insights=[], future_predictions=[], high_confidence_conclusions=[], average_confidence=75.0,
    )

    with patch("agents.writer_plugin.get_llm", return_value=MagicMock()):
        agent = WriterAgent(PluginConfig(plugin_id="writer", plugin_type="agent", enabled=True))
        await agent.initialize()
        out = await agent.execute(AgentInput(
            query="AI coding productivity",
            context={
                "planner": planner,
                "search": search_out,
                "fact_checker": fc,
                "extracted_claims": ec,
                "claims": vc,
                "analyst": analyst,
                "consensus": consensus,
                "evidence_graph": graph,
            },
        ))

    report = out.result["report"]
    assert "**Accepted Sources Exposed to Writer:** 20/20" in report
    assert "**Citation Entailment Audit:**" in report
    assert "### [C1]" in report
    assert "Supporting Passage [S1]:" in report
