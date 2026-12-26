# Research OS — Data Model

## 1. Persistence Stores

| Store | Location | Purpose |
|---|---|---|
| SQLite (SQLAlchemy async + `aiosqlite`) | `backend/data/evidence_graph.db` | Evidence graph (`sources`, `claims`, `edges`, `concepts`, `topics`), sessions (`research_sessions`), and cross-session memory (`memory_chunks`) |
| JSON Session List (atomic temp+rename) | `backend/storage/sessions.json` | Backwards-compatible session archive (preserves legacy 118 sessions) |
| Run Artifact Checkpoints | `backend/data/research_runs/<session_id>/*.json`, `report.md` | Full per-stage intermediate outputs, incremental `analyst_checkpoint.json`, and rendered Markdown report |
| Recovery Checkpoints | `backend/storage/sessions/<session_id>/latest_checkpoint.json` | Atomic recovery snapshot written on workflow completion |

## 2. SQLite Schema & Additive Migrations

`backend/db/database.py::init_db()` runs `Base.metadata.create_all()` followed by non-destructive `ALTER TABLE ... ADD COLUMN` checks so existing `evidence_graph.db` files keep all historical rows.

- **`research_sessions`**: `id (PK)`, `query`, `title`, `status`, `created_at`, `updated_at`, `report`, `metrics_json`, `state_json`, `project_id`
- **`sources`**: `id (PK)`, `session_id` (first-seen owner, preserved on URL conflict so later sessions cannot hijack ownership), `url (UNIQUE)`, `domain`, `title`, `source_type`, `quality_score`, `credibility_score`, `domain_weight`, `author_idx`, `is_peer_reviewed`, `authors_json`, `publication_year`, `doi`, `venue`, `pdf_url`
- **`claims`**: `id (PK)`, `session_id` (preserved on conflict), `source_id (FK sources.id)`, `atomic_statement`, `exact_quote`, `subject`, `predicate`, `object_value`, `claim_type`, `verification_status`, `confidence`, `embedding_json`
- **`edges`**: `id (PK)`, `session_id` (preserved on conflict), `source_id`, `target_id`, `relationship_type` (`SUPPORTS | CONTRADICTS | BELONGS_TO | RELATES_TO | REFINES | DUPLICATES`), `confidence`, `semantic_divergence`
- **`memory_chunks`**: `id (PK)`, `session_id` (deleted on session delete), `project_id`, `source_url`, `title`, `content`, `created_at`, `embedding_json`

## 3. Canonical Metrics Contract

Computed once by `backend/graph/workflow_plugin.py::compute_canonical_metrics(state)` and shared across `validation_gate`, SSE `report` event, persistence, and UI:

- `sources_found` / `unique_sources` (search output count; distinct from `sources_filtered_out_search`)
- `documents_attempted`, `documents_extracted`, `documents_failed`, `words_extracted`
- `sources_accepted`, `sources_rejected`
- `claims_extracted`, `claims_verified`, `claims_contradicted`
- `evidence_nodes`, `evidence_source_nodes`, `evidence_claim_nodes`, `evidence_edges`, `clusters`
- `findings`, `consensus_findings`, `disputed_findings`, `emerging_findings`
- `average_quality_score`, `average_confidence`, `evidence_coverage` (linked graph claims / total graph claims × 100)
- `clusters` (silhouette-selected topic clusters excluding `-1` uncategorized zero-norm claims)
- `bibliography_entries`, `unique_cited_sources` (body), `citation_occurrences` (body)
- `unique_domains`, `provider_failures`
- Writer citation-entailment audit fields (in `## Integrity Report`): `accepted_sources_indexed`, `accepted_sources_exposed_union` (`X/N`), `sentences_audited`, `numbers_verified` / `numbers_checked` (`number_entailment_rate`), `quotes_verified` / `quotes_checked`, `spurious_tags_pruned`, `citations_reattributed`, `unsupported_removed`, `removed_unsupported` (audit log items: `{type, section, reasons, text}`), `context_warnings`
- Ephemeral Writer index record (`services/citation_entailment.py::ClaimEvidenceRecord`): `claim_ref` (`C#`), `claim_id`, `text`, `exact_quote`, `quotes_by_ref`, `verification_status`, `confidence`, `supporting_refs`, `contradicting_refs`, `numbers`, `source_domains`, `topic_hint`
