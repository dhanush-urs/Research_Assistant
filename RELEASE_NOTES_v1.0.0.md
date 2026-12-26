# Research OS — v1.0.0 Release Notes

**Release Date:** 2026-12-26  
**Repository:** `dhanush-urs/Research_Assistant` (`main` + uncommitted working tree pending review/approval)  
**Tag / Push / Deployment Status:** Prepared locally only — **not committed, pushed, or deployed**.

---

## Highlights

Research OS **v1.0.0** completes end-to-end remediation of the autonomous multi-agent research platform, including **sentence- and claim-level citation integrity**, **empty reasoning-output failover**, **removal of unsupported statistics from published reports**, and **false-positive-free full-corpus entity validation**.

### 1. Citation Integrity & Unsupported-Claim Removal
- **Claim-level provenance (`backend/services/citation_entailment.py`):** Deterministic `[C#]` `ClaimEvidenceRecord` entries built strictly from accepted (`status == "passed"`) graph edges, `verified_claims`, `extracted_claims`, and accepted document text — zero rejected-source leaks, zero fabricated quotes.
- **Full-corpus retrieval (no 15-source cap):** TF-IDF relevance retrieval + token-aware overflow batching across **all** accepted sources (`19/19` Q1 v6, `22/22` Q4 v6).
- **Published-report cleanliness (`remove_unsupported=True`):** Unsupported fabricated statistics, quotes, and broken table rows/bullets are **removed from the main report body** (never published with disclaimers) and preserved exclusively in `## Integrity Report` → `### Removed Unsupported Claims / Statistics (Audit Log)`.
- **Pinpoint verification:** Per-clause/per-source tag pruning, statistic/number verification (including scaled-token forms and bare-number token follow-ups like `"128,000 tokens ... up to 64,000."`), re-attribution to true owning accepted sources, verbatim quote checks (clearing stale `unsupported_claim` flags upon verified re-attribution), and polarity/context caveat checks.
- **Traceable Evidence Appendix:** `[C#]` entries with verification status, confidence, exact supporting/opposing `[[S#]]`, and verbatim `Supporting Passage [S#]` excerpts.

### 2. Resilience, Validation & Zero Degraded Sections
- **Empty reasoning-output handling (`openai_compat.py`, `model_router.py`, `writer_plugin.py`):** `<think>`-only or blank outputs raise `ProviderError` so `ModelRouter` retries within bounds and fails over across providers; Writer retries empty outputs, falls back to alternate profile `FAST_EXTRACTION` (`gemini`/`groq_fast`), and guarantees meaningful evidence-grounded prose via `_build_deterministic_section()` + `_ensure_non_empty_sections()`.
- **Sharp entity validation (`utils/validators.py`):** Strips sentence-leading directive/connective verbs (`"Choose MiniMax Code"` → `"MiniMax Code"`, verified in `[S7]`) before full-corpus grounding, keeping fabricated entities (`"Choose FakeLab Turbo"`) strictly flagged.
- **Canonical platform:** LangGraph pipeline (`workflow_plugin.py`), 5 live-verified free-tier models (`nvidia/nemotron-3.5-super-vl-120b-a12b`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`, `gemini-3.5-flash-lite`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`), OpenRouter wiring, batched checkpointed Analyst, `finish_reason`-aware Writer continuations, free academic + web search connectors, Next.js 16 workspace (interactive `EvidenceGraphCanvas`, `SessionHistoryDrawer`, `FollowUpChat`, `HypothesesView`), 15s SSE heartbeat/cancel/replay, and 6 verified export formats (`MD`, `PDF`, `DOCX`, `CSV`, `JSON`, `BibTeX`).

---

## Verified v1.0.0 Metrics

### Automated Checks & Security
| Check | Result |
|---|---|
| Backend `pytest` (`HF_HUB_OFFLINE=1`) | **`177 passed, 6 warnings`** (`28.73s`; 0 Research OS warnings) |
| Frontend `npm audit` / `--omit=dev` | **`0 vulnerabilities`** (down from 37) |
| Frontend `vitest` (`4.1.12`) | **`2/2 passed`** |
| TypeScript (`tsc --noEmit`) & ESLint | **`0` errors, `0` warnings** |
| Production build (`Next.js 16.5.3` Turbopack) | **Succeeded** (all 8 API proxy routes) |
| Playwright E2E (`1.63.0` vs live servers) | **`2/2 passed`** (`1.1m`) |
| Secret scan (`216` tracked + untracked files) | **`0` real secrets** (`1` fake `nvapi-FAKE_*` test fixture; `.env` untracked `0o600`) |
| Tracked runtime artifacts | **`0`** (`481` backed up & untracked via `git rm --cached`; preserved on disk) |
| Archived legacy v1 files | **`20`** moved to `backend/archive/legacy_v1/` (zero production imports) |

### Final Live Verification (`e2e-v6-q1` & `e2e-v6-q4`)
| Metric | Q1 v5 (pre-fix) | Q1 v6 (v1.0.0) | Q4 v5 (pre-fix) | Q4 v6 (v1.0.0) |
|---|---|---|---|---|
| Wall time | `414.8s` | `611.5s` | `351.9s` | `402.9s` |
| `Writer Status` | `completed_with_degradation` | **`completed`** | `completed_with_degradation` | **`completed`** |
| `Degraded Sections` / error stubs | `2/5` / `2` | **`0/5` / `0`** | `1/5` / `1` | **`0/5` / `0`** |
| Empty sections (`< 15` words) | — | **`[]`** (`216/633/42/371/598w`) | — | **`[]`** (`159/508/203/171/483w`) |
| `analyst_is_partial` / `truncated_sections` | `false` / `0` | **`false` / `0`** | `false` / `0` | **`false` / `0`** |
| `validation_warnings` | `[]` | **`[]`** | `["Choose AI-assisted, Choose MiniMax Code"]` | **`[]`** |
| Accepted sources exposed | `17/17` | **`19/19`** | `22/22` | **`22/22`** |
| Clauses with 4+ bundled tags | `0/64` | **`0/94` (0.0%)** | `0/45` | **`0/99` (0.0%)** |
| Claims w/ verified verbatim doc quote | `56/61` | **`74/74` (100.0%)** | `42/44` | **`48/48` (100.0%)** |
| Body stats verified (entailment engine) | `39/39` | **`46/46` (100.0%)** | `19/22` | **`43/43` (100.0%)** |
| Independent pinpoint stat rate | `38/39` (97.4%) | **`41/42` (97.6%)\*** | `19/22` (86.4%) | **`43/43` (100.0%)** |
| Unverified published stats (body) | `0` | **`0`** | `3` (qualified) | **`0`** |
| Removed to audit log only | `0` | **`4`** | `0` | **`1`** |
| Invalid IDs / rejected sources cited | `0` / `0` | **`0` / `0`** | `0` / `0` | **`0` / `0`** |
| Exports (MD / PDF / BibTeX / CSV) | 50,167 / 19p / 17 / 61 | **62,771 / 23p / 19 / 74** | 45,977 / 18p / 22 / 44 | **53,996 / 19p / 22 / 48** |

\* In Q1 v6 `Comparative Analysis` row line 15 (`| Context window scale | ... [[S3]]. | [[S3]] [[S4]] |`), the owning source `[[S4]]` for `"200,000 tokens"` is in column 3 of the same row (and cited directly in prose lines 7, 42, 60, and 80).

---

## Known Limitations & External Blockers

1. **Conservative audit-log removals:** In Q1 v6, 2 `contradicted: [[S#]]` table rows and 2 caveat lines (`4` total) were moved to the Integrity Report audit log; in Q4 v6, 1 Tier-5 meta-disclaimer sentence was moved to the audit log. Zero unverified statistics remained in either published body.
2. **Minor citation spacing cosmetic artifact:** One prose sentence in Q1 v6 line 7 contains duplicated tag text (`[[S4]].  [[S3]] [[S4]]`).
3. **OpenRouter fallback untested live:** Wired in `llm.py` / `ModelRouter`, blocked pending `OPENROUTER_API_KEY`.
4. **Academic polite-pool env vars:** `OPENALEX_EMAIL` / `CROSSREF_MAILTO` unset (transient Crossref 429s retried gracefully with polite pacing + TTL cache).
5. **Local shell env export:** `~/.zshrc:195` still contains a stale `NVIDIA_API_KEY` (HTTP 403); `./strt` bypasses it via `PREFER_DOTENV=1`.
6. **Multi-tenant SaaS auth / rate limiting:** Single shared `API_KEY_AUTH` (`hmac.compare_digest`); OAuth/JWT user-scoped DB ownership and reverse-proxy HTTP rate limiting are required before public multi-user hosting.
7. **Remote CI & deployment:** `.github/workflows/ci.yml` is validated locally only; no remote CI run or cloud deployment has been executed.

---

## Quick Start

```bash
cp .env.example .env && chmod 600 .env
# Add NVIDIA_API_KEY, GEMINI_API_KEY, GROQ_API_KEY (optional: TAVILY_API_KEY, OPENROUTER_API_KEY, OPENALEX_EMAIL, CROSSREF_MAILTO)
./strt   # starts backend (:8000) with PREFER_DOTENV=1 and frontend (:3000)
```
