# Changelog

## v1.0.0 — 2026-12-26 — Citation Integrity, Release-Blocker Fixes & Final Release

### Fixed & Added (Release-Blocking Stabilization)
- **Empty reasoning outputs (`backend/providers/openai_compat.py`, `backend/routing/model_router.py`, `backend/agents/writer_plugin.py`)**: `<think>`-only or blank visible text now raises `ProviderError` so `ModelRouter` retries within bounds and fails over across providers. `_generate_section()` adds bounded empty-output retries, alternate-profile recovery (`FAST_EXTRACTION`), deterministic evidence-grounded `_build_deterministic_section()` fallback, and `_ensure_non_empty_sections()`. Live Q1 v6 & Q4 v6 achieved **`Writer Status: completed`, `0/5` degraded sections, `0` error stubs, `0` empty sections**.
- **Unsupported stat removal to audit log (`backend/services/citation_entailment.py`, `backend/agents/writer_plugin.py`)**: Default `remove_unsupported=True` removes unverified statistics, fabricated quotes, and unbacked table rows/sentences/bullets cleanly from the main report body BEFORE `validate_report_combined()`, preserving removed text solely inside `## Integrity Report` (`### Removed Unsupported Claims / Statistics (Audit Log)`). Added bare-number token follow-up matching (fixes Q1 v5 `"64,000"` mismatch). Fixed quote re-attribution clearing stale `"unsupported_claim"` flag.
- **False-positive entity warning (`backend/utils/validators.py`)**: Stripped sentence-leading directive/connective verbs (`"Choose MiniMax Code"` → `"MiniMax Code"`, verbatim in `[S7]`) before full-corpus grounding, keeping fabricated entities (`"Choose FakeLab Turbo"`) strictly flagged. Both Q1 v6 & Q4 v6 achieved **`validation_warnings: []`**.
- **Regression tests (`backend/tests/test_v1_release_blockers.py`)**: Added 7 focused tests covering every release-blocking fix; full suite **`177 passed, 6 warnings`**.

### Fixed & Added (Citation Integrity)
- **Sentence- & claim-level citation entailment (`backend/services/citation_entailment.py`)**: Replaced cluster-level citation bundling and `_compact_evidence_brief(max_sources=15)` with `ClaimEvidenceRecord` provenance indexing, TF-IDF relevance retrieval + token-aware overflow batching across **all** accepted sources (`17/17` Q1 v5, `22/22` Q4 v5), `[C#]` Evidence Appendix with verbatim `Supporting Passage [S#]` quotes, and post-generation `audit_and_repair_citations()` checking:
  - Per-clause/per-source entailment (prunes spurious cluster-bundled `[[S#]]` tags).
  - Statistic/number verification, scaled-token normalization (`500K` ↔ `500,000`, `1.1M` ↔ `Tokens 400k-1.1M`), and re-attribution to true owning accepted sources.
  - Verbatim quotation checks (≥ 20 chars), directional polarity-inversion detection, and contradicted-claim context caveats.
  - Explicit inline qualification (`*(statistic unverified in accepted evidence)*` / `*(unverified in accepted evidence)*`) instead of fabricating citations.
- **Workflow & Writer wiring (`backend/graph/workflow_plugin.py`, `backend/agents/writer_plugin.py`)**: Forwarded `extracted_claims` into `writer_node`, enforced strict single-claim inline citation prompt rules, and added `Accepted Sources Exposed to Writer` and `Citation Entailment Audit` reporting to `## Integrity Report`.
- **Tests (`backend/tests/test_citation_integrity.py`, `test_final_correctness.py`)**: Added 8 focused citation-integrity regression tests; updated `test_quantitative_guardrail` to assert `_CITATION_RULES` injected by `run_writer`.

### Verified
- **`170 passed, 6 warnings`** offline pytest (`0` Research OS warnings).
- Frontend **`0` npm vulnerabilities**, `vitest 2/2`, `tsc`, `eslint`, `next build` (`Next.js 16.5.3`), Playwright E2E **`2/2` passed**.
- Secret scan across `214` files: **`0` real secrets** (`.env` untracked, `0o600`).
- Live v1.0.0 runs: **Q1 v5** (`414.8s`, `6` 429s, `17/17` exposed, `0/64` 4+ bundled clauses, `38/39` automated / `39/39` human-verified stat pinpoint accuracy, `0` unverified stats); **Q4 v5** (`351.9s`, **`0` 429s**, `22/22` exposed, `0/45` 4+ bundled clauses, `0` wrong-source stats, all 3 LLM-hallucinated table ranges caught & qualified).
- See [RELEASE_NOTES_v1.0.0.md](file:///Users/dhanushursmk/Desktop/untitled%20folder/Research_Assistant/RELEASE_NOTES_v1.0.0.md) for full details and disclosed limitations.

## 2026-12-25 (Phase 4) — Final Release Stabilization

### Fixed
- **Analyst timeout (`agents/analyst_plugin.py`, `graph/workflow_plugin.py`)**: Replaced monolithic 90s LLM call with bounded batches (`5` findings/batch, `Semaphore(2)`), atomic `analyst_checkpoint.json` persistence after each batch, provider-aware `batch_timeout` (`90–180s`), single retry per batch, and `TIMEOUTS["analyst"] = 300`. Both Q1 v4 (`28.3s`) and Q4 v4 (`37.7s`) completed **`2/2` batches** with **`analyst_is_partial: false`**.
- **Writer truncation (`providers/openai_compat.py`, `agents/writer_plugin.py`)**: Extracted `finish_reason` across OpenAI-compatible providers; added `_is_truncated_section()`, up to 2 targeted continuations with overlap deduplication, inline citation stripping on continued output, and final completeness validation. Both Q1 v4 and Q4 v4 produced **`0` truncated sections**.
- **Adaptive provider scheduling (`routing/model_router.py`, `config.py`)**: Added dedicated `gemini` quota (`12 RPM`, `1.5s` base delay) plus `1.5×` exponential backoff on 429 (cap `12s`) and `0.9×` decay on success. Live 429s dropped Q1 **`15 → 9` (-40%)** and Q4 **`9 → 2` (-77.8%)**.

### Verified
- Added `backend/tests/test_phase4_stabilization.py` (`6` tests); full offline suite **`162 passed, 6 warnings`**.
- Frontend **`0` npm vulnerabilities**, `vitest 2/2`, `tsc`, `eslint`, `next build`, and Playwright E2E **`2/2` passed**.
- Manual claim-to-source entailment audit (`entailment_audit_v4.json`): **Q1 v4 `98.7%` exact quote match / Q4 v4 `95.7%`**, `100.0%` high token overlap (`≥ 0.70`), `0` rejected-source leaks, `0` invalid inline IDs across `522` citations; documented cluster-level citation bundling honestly as a future pinpoint-attribution improvement.

## 2026-12-25 (Phase 3) — Performance, Accuracy, Interactive Graph & History Drawer, 0 npm Advisories

### Performance & Accuracy
- **Parallelized pipeline (`writer_plugin.py`, `claim_extractor_plugin.py`, `consensus_engine.py`)**: Raised writer concurrency (`Semaphore(4)`), parallelized per-document chunk extraction (`Semaphore(4)`), and raised consensus synthesis concurrency (`Semaphore(4)`). Live Q1 total runtime dropped **`758.2s → 433.4s` (-42.8%)**, writer **`233.4s → 98.7s` (-57.7%)**, tokens **`127,096 → 107,461` (-15.4%)**, while Q4 claim extraction dropped **`68.0s → 13.3s` (-80.4%)**.
- **Full-corpus entity grounding (`utils/validators.py`, `writer_plugin.py`)**: Removed the arbitrary 80-entity truncation cap via `find_unmatched_entities()`; live Q1 v3 & Q4 v3 both produced **`0` false validation warnings**.
- **Robust clustering (`evidence_graph_plugin.py`)**: Fixed Q4's single-cluster collapse (`ValueError: Cosine affinity cannot be used when X contains zero vectors`) using `min_df=1` retry, `-1` uncategorized routing, L2-normalized Euclidean ward linkage, and silhouette-optimal `k`. Live Q4 recovered **`1 → 10` clusters** and **`1 → 8` findings**.
- **Per-provider quotas (`routing/model_router.py`, `config.py`)**: Split `groq_fast` (**10 RPM / 7500 TPM / 6s delay**) from `groq` (**20 RPM / 3s delay**).
- **Academic pacing & caching (`services/academic_search.py`, `services/free_web_search.py`)**: Added query compaction, per-host polite pacing, optional `mailto=` polite-pool support, single `Retry-After` retry, and 15-min TTL caching; `OpenAlex` succeeded on both Q1 v3 and Q4 v3.

### Added
- `frontend/components/EvidenceGraphCanvas.tsx`: Interactive SVG Evidence Graph (pan/zoom, type & edge filters, search, click-to-inspect node sidebar, source-to-claim-to-topic traceability).
- `frontend/components/SessionHistoryDrawer.tsx`: Slide-over History drawer (search, inline rename, reopen full artifacts, PDF/MD export, confirmed delete).
- `backend/pytest.ini` (`asyncio_default_fixture_loop_scope = function`) and `backend/tests/test_phase3_verification.py` (8 tests).

### Security, Hygiene & Warnings
- **`npm audit`**: Semver-safe override `"postcss-selector-parser": "6.1.6"` for `@tailwindcss/typography` brought advisories from **`37 → 2 → 0`**.
- **Timing-safe auth (`backend/main.py`)**: Switched `API_KEY_AUTH` check to `hmac.compare_digest()`.
- **Backend warnings**: Replaced `datetime.utcnow()` across `core/{event_bus,plugin,agent_registry}.py` & `tests/test_plugin_system.py` — pytest warnings dropped **`960 → 129 → 6`** (0 warnings in Research OS code).
- **Legacy archival**: Moved **20** verified unreferenced files (`graph/workflow.py`, 13 `agents/*.py`, 6 `engine/*.py`) into `backend/archive/legacy_v1/`.

## 2026-12-25 (Phase 2) — Security Upgrades, Free Web Search, UI Tabs, Hygiene & Full E2E

### Fixed
- **Frontend dependencies (`npm audit`)**: Upgraded `next@16.5.3`, `eslint-config-next@16.5.3`, `shadcn@4.24.1`, `vitest@4.1.12`, and ran non-forcing `npm audit fix`, reducing advisories from **37 → 2** (`0 critical, 0 high, 2 moderate` — only `@tailwindcss/typography@0.5.20` / `postcss-selector-parser <=6.1.5`).
- **Env precedence (`config.py`, `llm.py`, `strt`)**: Added opt-in `PREFER_DOTENV=1` (set automatically by `./strt` when `.env` exists) and secret-free mismatch warning when OS env shadows `.env`.
- **Playwright-discovered UI bugs (`page.tsx`, `components/ui/tabs.tsx`)**: Mapped intermediate SSE `state` events (`PLANNING`, etc.) to `RUNNING` so header doesn't flash `Complete`/`Run` mid-execution; fixed `@base-ui/react/tabs` panel hiding (`[&[hidden]]:hidden`).
- **Source categorization (`extractor_plugin.py`)**: Classified `huggingface.co/papers/...` as `Industry Research`.
- **Session isolation (`workflow_plugin.py`, `api/routes.py`)**: Preserved first-seen `session_id` on shared URL/claim/edge conflicts; deleted `memory_chunks` on session delete.
- **Export robustness (`export_service.py`)**: Defaulted missing `quality_score`/`domain`/`title` on legacy source dicts in BibTeX/export loader.
- **Empty-session hypotheses guard (`research_tools.py`)**: Returned empty labeled response without calling LLM when session has zero sources/claims.
- **Academic politeness (`academic_search.py`)**: Added single `Retry-After` retry (capped 5s) on Crossref 429.

### Added
- `backend/services/free_web_search.py`: Free unauthenticated official JSON web connectors (`Wikipedia`, `HN Algolia`, `DuckDuckGo Instant Answer`) integrated into `search_plugin.py` fallback.
- Frontend `Follow-up Chat` and `Hypotheses` tabs (`frontend/components/FollowUpChat.tsx`, `HypothesesView.tsx`) and Next.js proxy routes (`/api/sessions/[id]/chat`, `/api/sessions/[id]/hypotheses`), plus `BACKEND_URL` env support in `sessions/route.ts` and `sessions/[id]/route.ts`.
- `backend/tests/test_phase2_verification.py`: 9 new tests covering env precedence, free web search, Crossref 429, SSE replay/cancel/monotonicity, restart recovery, session isolation, and content-level export validation (all 6 formats).

### Changed
- Migrated all 8 remaining legacy tests (`test_source_categorization`, `test_source_scoring`, `test_filtering_audit`, `test_claim_extraction`, `test_architecture_fixes`, `test_final_correctness`, `test_writer_degradation`, `test_recovery`) to production `*_plugin.py` / `workflow_plugin.py`.
- Backed up (`7,371,706` B tarball + SHA-256 manifest) and untracked all 481 tracked runtime artifacts via `git rm --cached` (files kept intact on disk; git history untouched); ignored `storage/` & `backend/storage/`.
- Verified **148/148** offline `pytest`, **2/2** `vitest`, **0** `tsc`/`eslint` errors, `next build` (`16.5.3`), **2/2** live Playwright E2E, live Q1 v2–Q5 E2E, and live `/chat` + `/hypotheses` verification.

## 2026-12-25 — Research OS Audit, Remediation & ModelRouter Reconfiguration

### Fixed (P0/P1)
- **`workflow_plugin.py`**: Added `"consensus"` and `"validation_gate"` to `safe_node` `_STATE_MAPPING` (previously `consensus_node` returned `None`); wired `validation_gate_node` into LangGraph; propagated `asyncio.CancelledError`; made `register_agents()` idempotent; fixed `writer` fallback factory; fixed `report.md` writing JSON; fixed SQLite UPSERTs + `session_id` + missing `await db.commit()`; added canonical metrics reconciliation (`compute_canonical_metrics`).
- **`claim_extractor_plugin.py`**: Enforced strict `status == "passed"` filtering (fixes rejected high-quality docs displacing accepted docs), per-claim schema validation, claim normalization dedup, prompt-injection wrapping, and removed legacy `agents.extractor` import.
- **`claim_verifier_plugin.py`**: Converted `SentenceTransformer` to lazy thread-safe loading off the event loop; filtered strictly to accepted documents; fixed `len == 1` clustering crash; avoided false year contradictions; added explicit verification states & `source_domain_count`; marked `unverified` on embedding failure.
- **`evidence_graph_plugin.py`**: Fixed `SourceNode.url` storing only `netloc`; switched to deterministic SHA-256 IDs; preserved academic metadata & claim verification status; fixed `TruncatedSVD` bounds; routed topic naming to `LIGHTWEIGHT` with `Semaphore(3)`.
- **`consensus_engine.py`**: Lazy `llm` initialization, root-domain diversity weighting, rejected-source exclusion, bounded `Semaphore(3)` concurrency, prompt-injection delimiters.
- **`analyst_plugin.py`**: Preserved structured `consensus_findings` & `conflicting_findings` on `AnalystOutput`; computed real `verification_coverage`.
- **`writer_plugin.py`**: Switched to centralized `CitationEngine` (IEEE, APA, BibTeX); restricted body citations to accepted sources; stopped duplicating full appendices inside failed sections; tracked real `degraded_sections`; fixed tautological `coverage_score`; protected appendices during validation/citation stripping; enriched `evidence_entities` vocabulary; bounded parallel section generation.
- **`extractor_plugin.py`**: Added SSRF validation (`validate_safe_url`) with DNS/IP & redirect checks, content-type allowlist, 5 MiB byte cap, `pypdf` extraction, bounded `Semaphore(6)` concurrency, HTTPS Web Archive URL, accurate failure counts, honest API abstract fallback.
- **`fact_checker_plugin.py`**: Routed relevance checks to `FACT_CHECKING` (`gemini-3.5-flash-lite`), reduced burst semaphore from 15 to 4, added prompt-injection delimiters, lexical fallback on LLM failure, consistent `rejected_documents`.
- **`search_plugin.py`**: Fixed missing `datetime` import, unsafe `.close()`, dict/object `plan()`, domain-suffix `BAD_DOMAINS` matching, URL normalization, and integrated official free academic connectors.
- **`config.py` / `llm.py` / `routing/model_router.py` / `providers/*`**: Removed dummy keys; wired `OpenRouterProvider`; switched to verified live free-tier models (`nvidia/nemotron-3.5-super-vl-120b-a12b`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`, `gemini-3.5-flash-lite`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`); added shared `openai_compat.py` with `Retry-After` header extraction, token tracking, secret redaction, per-provider cooldown failover, sliding-window Groq 8k TPM pacing, and reasoning-model `max_tokens` headroom.
- **`utils/parser.py` / `utils/rate_limiter.py` / `utils/session_manager.py`**: Fixed false `"blocked"` refusal bug, `<think>` stripping, `available_tokens` `async` SyntaxError, atomic writes, path-traversal guards, timezone-aware UTC timestamps.
- **`frontend/`**: Fixed `layout.tsx` title, `vitest.config.ts` Playwright exclusion, `SourceExplorer.tsx` URL crash / merge priority / diversity case / literal `{rejectedSources.length}`, `FindingsView.tsx` confidence scaling, `ReportViewer.tsx` `filtered_count` bug + export buttons, `ETAEstimator.tsx` stale refs & lint error, `PipelineTimeline.tsx` missing nodes, `page.tsx` real `/api/providers` badge + Live Metrics + Stop button, XSS `safeUrl()` guards.
- **`tests/`**: Mocked `test_recovery.py`, fixed calendar bug in `test_source_scoring.py`, updated `test_writer_fallback.py` honest error status, added 25 production regression tests in `test_remediation_regression.py`.

### Added
- `backend/utils/security.py`, `backend/services/academic_search.py`, `backend/services/citation_engine.py`, `backend/services/export_service.py`, `backend/services/memory_service.py`, `backend/services/research_tools.py`, `backend/providers/openai_compat.py`, `backend/requirements-dev.txt`, `.github/workflows/ci.yml`.
- API endpoints: `/api/health`, `/api/ready`, `/api/providers`, `/api/research/{id}/cancel`, `/api/research/{id}/events`, `PATCH /api/sessions/{id}`, `/api/sessions/import`, `/api/sessions/{id}/export`, `/api/sessions/{id}/chat`, `/api/sessions/{id}/hypotheses`, `/api/memory/search`.
- Deliverables: `AUDIT_REPORT.md`, `IMPLEMENTATION_PLAN.md`, `FEATURE_MATRIX.md`, `ARCHITECTURE.md`, `API_CONTRACT.md`, `DATA_MODEL.md`, `SECURITY_AUDIT.md`, `TEST_REPORT.md`, `DEPLOYMENT.md`, `CHANGELOG.md`.
