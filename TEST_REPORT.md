# Research OS — Test & Verification Report

## 1. Baseline (Before Fixes)

- **Backend `pytest`:**
  - Raw command failed during collection in global Python 3.13 (`websockets 12.0` lacked `websockets.asyncio` required by `langgraph-sdk`). Created `backend/venv` with `websockets>=14.0,<16.0`.
  - First run hung in `tests/test_recovery.py` (unmocked real network/LLM calls) and `claim_verifier_plugin.py` eagerly downloaded `all-MiniLM-L6-v2` (90.9 MB) during import.
  - Excluding `test_recovery.py`: **`107 passed, 1 failed` (`test_source_scoring.py::test_recency_bonus` calendar drift: `assert 20 == 25`), `224 warnings`**.
- **Frontend:**
  - `npx vitest run`: **`1 failed | 1 passed`** (Vitest mistakenly collected Playwright `test-browser.spec.ts`; `fake-timers.test.ts` passed `2/2`).
  - `npx tsc --noEmit`: 0 errors.
  - `npm run lint`: 0 errors.
  - `npm run build`: succeeded.

## 2. Post-Remediation Automated Verification

- **Backend `pytest` (`HF_HUB_OFFLINE=1`):**
  - **`177 passed, 6 warnings in 28.73s`** (all `170` existing + `7` new v1.0.0 release-blocker tests in `test_v1_release_blockers.py`; zero warnings in Research OS code).
- **Frontend:**
  - `npm audit --omit=dev` & `npm audit`: **`0 vulnerabilities`** (`0 critical, 0 high, 0 moderate, 0 low`).
  - `npx vitest run` (`v4.1.12`): **`2/2 passed`**.
  - `npx tsc --noEmit`: **0 errors**.
  - `npm run lint`: **0 errors, 0 warnings**.
  - `npm run build` (`Next.js 16.5.3` Turbopack): **succeeded** (all 8 API proxy routes).
- **Playwright E2E (`1.63.0` vs live `uvicorn` + `next start`):**
  - `test-browser.spec.ts`: **`2 passed (1.1m)`** (Test 1: `1.6s`, Test 2: `1.1m`).
  - Previous Phase 3 populated interactive Evidence Graph smoke: **`GRAPH_SMOKE_OK nodeCount=115`**.

## 3. Live Provider Connectivity Tests (Real APIs, Free Tier Only)

| Provider Alias | Model ID | Direct Smoke Status | Latency | Usage |
|---|---|---|---|---|
| `nvidia` | `nvidia/nemotron-3-ultra-550b-a55b` | **FAILED (404)** — "Not found for account" (and stale shell key gave 403) | 2003ms | — |
| `nvidia` (legacy) | `nvidia/nemotron-3-super-120b-a12b` | **FAILED (410 Gone)** — EOL `2026-10-03T09:00:00Z` | 367ms | — |
| `nvidia` (active) | `nvidia/nemotron-3.5-super-vl-120b-a12b` | **OK** | 1610ms | 66 tokens |
| `nvidia_super` (active) | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | **OK** | 903ms | 55 tokens |
| `nvidia` (candidate) | `nvidia/nemotron-3.5-lightning-30b-a3b` | **OK** (high reasoning token usage) | 3014ms | 151 tokens |
| `nvidia` (candidate) | `nvidia/nemotron-3.5-bolt-e4b` | **FAILED** (`ReadTimeout` > 30s) | >30s | — |
| `gemini` (active) | `gemini-3.5-flash-lite` | **OK** | 4311ms | 16 tokens |
| `gemini` (candidate) | `gemini-flash-lite-latest` | **OK** | 2061ms | 16 tokens |
| `gemini` (candidate) | `gemini-3.1-flash-lite` | **OK** | 2517ms | 16 tokens |
| `gemini` (candidate) | `gemini-2.5-flash-lite` | **FAILED (404)** — deprecated for new users | 432ms | — |
| `groq` (active) | `openai/gpt-oss-120b` | **OK** (8000 TPM limit) | 564ms | 167 tokens |
| `groq_fast` (active) | `openai/gpt-oss-20b` | **OK** (8000 TPM limit) | 690ms | 150 tokens |
| `openrouter` | `nvidia/nemotron-3-ultra-550b-a55b:free` | **NOT TESTED** (no API key supplied; public catalog lists it as free) | — | — |

## 4. Real-Provider End-to-End Validation Matrix (Q1–Q5)

All runs executed with `PREFER_DOTENV=1` using live free-tier providers (`nvidia`, `nvidia_super`, `gemini`, `groq_fast`) + Tavily + official academic connectors.

| Scenario | Session ID | Time | Failed Stages | Connectors | Sources (Acc/Rej) | Words | Claims (Ext/Ver/Con) | Nodes / Edges / Clusters | Findings (Con/Dis/Emg) | Avg Conf / Cov | Analyst Partial | Truncated | MD Chars | PDF Pages / Atkinson | DOCX Paras (Tables) | CSV Rows | BibTeX Entries (Balanced) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Q1 v1** (pre-`max_tokens` fix, no Tavily) | `e2e-validation-q1` | 299.7s | `[]` | academic:21 | 21 (6/15) | 10,126 | 26 / 24 / 0 | 45 / 49 / 6 | 4 (2/0/2) | 50.0% / 100.0% | `true` | 2 | 21,633 | 9p / `false` | 220 (1) | 24 | 6 (`true`) |
| **Q1 v2** (Technical Comparison) | `e2e-v2-q1` | 758.2s | `[]` | tavily:34 | 34 (17/17) | 33,719 | 87 / 76 / 1 | 111 / 162 / 12 | 10 (6/1/3) | 75.7% / 100.0% | `false` | **0** | 48,811 | 19p / `false` | 491 (1) | 77 | 17 (`true`) |
| **Q2** (Industry 5-yr) | `e2e-v2-q2` | 463.1s | `[]` | tavily:43, arxiv:5 | 48 (28/20) | 49,405 | 73 / 53 / 2 | 103 / 118 / 12 | 9 (5/1/3) | 80.5% / 100.0% | `false` | **0** | 58,770 | 20p / `false` | 508 (0) | 55 | 28 (`true`) |
| **Q3** (Academic Comparison) | `e2e-v2-q3` | 533.1s | `[]` | tavily:34, arxiv:5 | 39 (11/28) | 24,445 | 84 / 70 / 0 | 109 / 150 / 12 | 10 (8/0/2) | 67.0% / 100.0% | `false` | **0** | 35,474 | 15p / `false` | 415 (0) | 70 | 11 (`true`) |
| **Q4** (Contradictory Evidence) | `e2e-v2-q4` | 283.4s | `[]` | tavily:40, arxiv:11, openalex:5 | 56 (22/34) | 42,479 | 68 / 52 / 2 | 110 / 113 / 1 | 1 (0/1/0) | 90.0% / 100.0% | `false` | **0** | 43,046 | 17p / `false` | 453 (1) | 54 | 22 (`true`) |
| **Q5** (Failure Scenario) | `e2e-v2-q5` | 2.7s | expected fail-fast | disabled | 0 (0/0) | 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 | — | — | — | 985 (Failure Report) | — | — | 0 | 0 |

### Provider Telemetry (Q1 v2 + cumulative Q2–Q4)
- **Q1 v2:** `nvidia` 19/19 (64,269 tok), `nvidia_super` 4/4 (17,423 tok), `gemini` 32/38 (5× 429 failover, 22,833 tok), `groq_fast` 19/24 (5× 429 failover, 22,571 tok).
- **Q2–Q4 cumulative:** `nvidia` 45/45 (127,310 tok), `nvidia_super` 24/24 (52,684 tok), `gemini` 93/111 (18× 429 failover, 64,150 tok), `groq_fast` 59/75 (16× 429 failover, 60,062 tok).
- **Live Follow-up Chat & Hypotheses on `e2e-v2-q1`:**
  - `answer_followup_question`: `citations_valid: true`, `unique_cited_sources: 9`, `invalid_citations_stripped: []`.
  - `generate_hypotheses_and_experiments`: `5` proposed hypotheses, `4` proposed experiments, `7` datasets, `7` benchmarks (`all_labeled: true`).
- **Live Next.js Proxy Smoke (empty legacy session `eadb567b`):**
  - `GET /api/sessions`: `200`, `export PDF`: `200 (501,728 B)`, `DOCX`: `200 (37,478 B)`, `CSV`: `200 (142 B)`, `BibTeX`: `200 (48 B)`, `POST /chat`: `200` (honestly reported zero findings).

## 5. Phase 3 Before-vs-After Live E2E Benchmark

| Metric | Q1 Phase 2 (`e2e-v2-q1`) | Q1 Phase 3 (`e2e-v3-q1`) | Delta | Q4 Phase 2 (`e2e-v2-q4`) | Q4 Phase 3 (`e2e-v3-q4`) | Delta |
|---|---|---|---|---|---|---|
| Total Wall Time | `758.2s` | **`433.4s`** | **-42.8%** | `283.4s` | `417.3s` | +47.2% (8× findings + 90s analyst timeout) |
| `sources.json` | `50.3s` (`tavily:34`) | **`24.3s`** (`tavily:32, arxiv:8, openalex:5`) | **-51.7%** | `16.2s` (`tavily:40, arxiv:11, openalex:5`) | `21.2s` (`tavily:41, arxiv:11, openalex:5`) | +5.0s (polite pacing) |
| `documents.json` | `51.0s` (21/34) | **`13.8s`** (37/45) | **-72.9%** | `20.7s` (37/56) | `26.2s` (39/57) | +5.5s |
| `extracted_claims.json` | `116.5s` | **`73.8s`** | **-36.7%** | `68.0s` | **`13.3s`** | **-80.4% (5.1× faster)** |
| `consensus.json` | `99.4s` | **`53.8s`** | **-45.9%** | `17.7s` (1 finding) | `49.1s` (8 findings) | 8× more findings |
| `analyst.json` | `58.7s` | `70.5s` | +11.8s | `29.2s` | `90.0s` (timeout fallback) | `is_partial: true` |
| `report.md` (`writer`) | `233.4s` | **`98.7s`** | **-57.7% (2.36× faster)** | `70.9s` | `104.6s` | 8× more findings |
| Total Tokens | `127,096` | **`107,461`** | **-15.4%** | — (cumulative) | `91,921` | — |
| Provider 429 Hits | `10` | `15` (all auto-recovered) | +5 | `~21` (est. share) | **`9`** | cleaner pacing |
| Sources / Accepted | `34` / `17` | **`45` / `20`** | +32% / +18% | `56` / `22` | `57` / `18` | +2% / -18% |
| Words Extracted | `33,719` | **`39,962`** | +18.5% | `42,479` | **`58,935`** | **+38.7%** |
| Clusters | `12` | **`10`** | balanced | `1` (collapsed!) | **`10`** | **Fixed zero-vector crash** |
| Findings (Con/Dis/Emg) | `10` (6/1/3) | `9` (6/1/2) | preserved | `1` (0/1/0) | **`8` (1/1/6)** | **+7 real findings** |
| Validation Warnings | `1` (false: `Gemini 1.5, OpenAI, DeepSeek V3`) | **`0` (`[]`)** | **100% eliminated** | `0` | **`0` (`[]`)** | clean |
| Evidence Coverage | `100.0%` | **`100.0%`** | preserved | `100.0%` | **`100.0%`** | preserved |
| BibTeX Entries (Balanced) | `17` (`true`) | **`20` (`true`)** | +3 | `22` (`true`) | `18` (`true`) | balanced |
| PDF Pages / Atkinson | 19p / `false` | 17p / `false` | clean | 17p / `false` | 15p / `false` | clean |
| Truncated Sections | `0` | **`0`** | clean | `0` | `1` (mid-sentence tail in `Detailed Findings`) | disclosed |

## 6. Final Release Stabilization (Phase 4) Live E2E & Entailment Audit

| Metric | Q1 Phase 3 (`e2e-v3-q1`) | Q1 Phase 4 (`e2e-v4-q1`) | Q4 Phase 3 (`e2e-v3-q4`) | Q4 Phase 4 (`e2e-v4-q4`) |
|---|---|---|---|---|
| Total Wall Time | `433.4s` | `492.8s` | `417.3s` | **`376.5s`** |
| `analyst.json` Time / Batches | `70.5s` (1 call) | **`28.3s` (2/2 checkpointed)** | `90.0s` (timeout) | **`37.7s` (2/2 checkpointed)** |
| `analyst_is_partial` | `false` | **`false`** | `true` | **`false`** |
| `truncated_sections` (strict `_is_truncated_section`) | `0` | **`0`** | `1` | **`0`** |
| `validation_warnings` | `[]` | **`[]`** | `[]` | **`[]`** |
| Provider `429` Hits | `15` | **`9` (-40.0%)** | `9` | **`2` (-77.8%)** |
| Total Tokens | `107,461` | `130,217` | `91,921` | `108,490` |
| Clusters / Findings | `10` / `9` | **`10` / `8`** | `10` / `8` | **`10` / `6`** |
| Evidence Coverage | `100.0%` | **`100.0%`** | `100.0%` | **`100.0%`** |
| Exports (MD / PDF / BibTeX / CSV) | 45,297 / 17p / 20 / 60 | **45,175 / 17p / 19 (bal) / 64** | 37,565 / 15p / 18 / 50 | **44,952 / 16p / 18 (bal) / 55** |
| PDF Atkinson Warnings | `false` | **`false`** | `false` | **`false`** |

### Manual Claim-to-Source Entailment & Inline Citation Audit (`entailment_audit_v4.json`)
- **`e2e-v4-q1`:** `76` extracted claims, **`0`** rejected-source leaks, **`75/76` (`98.7%`) exact verbatim quote match**, **`76/76` (`100.0%`) token overlap ≥ 0.70**, `222` inline citations, **`0` invalid IDs**, **`0` non-passed sources cited**.
- **`e2e-v4-q4`:** `69` extracted claims, **`0`** rejected-source leaks, **`66/69` (`95.7%`) exact verbatim quote match**, **`69/69` (`100.0%`) token overlap ≥ 0.70**, `300` inline citations, **`0` invalid IDs**, **`0` non-passed sources cited**.
- **Sample inspection note (Q4 v4):** Quantitative figures in the Writer body genuinely appear in the accepted cited corpus (`"SWE-bench Verified"` → `S5`, `"21–98%"` → `S6`, `"19% slower"` → `S6/S8/S16/S17`, `"Lines-of-code"` → `S7/S10/S12/S15`, `"10%"` → `S5/S10/S13/S14/S16`), **but** inline tags sometimes bundle cluster-level sources rather than pinpoint single-sentence sources (e.g., `"19% slower"` tagged `[[S1]] [[S5]] [[S7]]`), and `_compact_evidence_brief(max_sources=15)` exposed 15 of 18 accepted sources to section prompts.

## 7. v1.0.0 Citation-Integrity Fix (Phase 5) Before-vs-After Pinpoint Audit

Independent audit (`pinpoint_audit_v4_baseline.json` vs `pinpoint_audit_v5.json`) checks **every cited clause's statistics and `[[S#]]` ownership** directly against accepted (`status == "passed"`) source documents — not cluster union.

| Metric | Q1 v4 (`e2e-v4-q1`) | Q1 v5 (`e2e-v5-q1`) | Q4 v4 (`e2e-v4-q4`) | Q4 v5 (`e2e-v5-q4`) |
|---|---|---|---|---|
| Total Wall Time | `492.8s` | **`414.8s` (-15.8%)** | `376.5s` | **`351.9s` (-6.5%)** |
| Provider `429` Hits | `9` | **`6` (-33.3%)** | `2` | **`0` (-100%)** |
| Total Tokens | `130,217` | `124,596` | `108,490` | `110,204` |
| `analyst_is_partial` | `false` | **`false`** | `false` | **`false`** |
| `truncated_sections` | `0` | **`0`** | `0` | **`0`** |
| Accepted Sources Exposed to Writer | `15/19` (78.9% cap) | **`17/17` (100%)** | `15/18` (83.3% cap) | **`22/22` (100%)** |
| Clauses with 4+ Bundled Tags | `27/42` (64.3%) | **`0/64` (0.0%)** | `31/82` (37.8%) | **`0/45` (0.0%)** |
| Inline Citations / Unique Cited | `222` / `10` | `73` / `9` | `300` / `15` | `49` / `6` |
| Invalid IDs / Rejected Cited | `0` / `0` | **`0` / `0`** | `0` / `0` | **`0` / `0`** |
| Claims w/ Verbatim Doc Quote | — | **`56/61`** (`61/61` appendix) | — | **`42/44`** (`44/44` appendix) |
| Pinpoint Stat Rate (automated) | `41/65` (63.1%) | **`38/39` (97.4%)* ** | `70/73` (95.9%) | `19/22` (86.4%)** |
| Wrong-Source Stats | `21` | **`1*` (`0` human-verified)** | `2` (`19%`, `38%`) | **`0`** |
| Unverified Stats | `3` | **`0`** | `1` | **`3**` (all caught & qualified)** |
| Degraded Sections (honest `ValueError` empty provider output) | `0` | `2/5` | `0` | `1/5` |
| Exports (MD / PDF / BibTeX / CSV) | 45,175 / 17p / 19 / 64 | **50,167 / 19p / 17 (bal) / 61** | 44,952 / 16p / 18 / 55 | **45,977 / 18p / 22 (bal) / 44** |
| PDF Atkinson Warnings | `false` | **`false`** | `false` | **`false`** |

\* Q1 v5's sole automated mismatch (`"64,000 tokens"`) is verbatim in cited `[S6]` (`"GPT-4, rated at 128,000 tokens, cleared it only up to 64,000."`, omitting the repeated word `"tokens"`). Human-verified pinpoint stat accuracy on Q1 v5 is **`39/39` (`100.0%`)**.  
\*\* On Q4 v5, the LLM attempted to insert three ungrounded table ranges (`15–29%`, `31–47%`, `18–34%`) plus one unsupported summary sentence; **`audit_and_repair_citations()` caught all four** (confirmed absent across all 22 accepted docs), qualified them inline (`*(statistic unverified in accepted evidence)*` / `*(unverified in accepted evidence)*`), and honestly set `Writer Status: completed_with_degradation`.  
- **Offline v4 dry-run check:** Running `audit_and_repair_citations()` directly on saved `e2e-v4-q4` caught `"19%"` misattributed to `[1, 5, 7]` → repaired to `[[S6]]` (`score=1.14`) and `"38%"` `[1, 5, 6]` → `[[S9]]` (`score=0.92`), pruning `131` spurious tags; on `e2e-v4-q1`, repaired `7` attributions and pruned `71` spurious tags.
- **Disclosed v1.0.0 runtime findings:** Occasional free-tier empty LLM responses triggered `ValueError` section degradation in `2/5` sections on Q1 v5 (`Comparative Analysis`, `Research Gaps & Limitations`) and `1/5` on Q4 v5 (`Research Gaps & Limitations`); Q4 v5 validation warned on 3-word phrase `Choose MiniMax Code` (`MiniMax` is verified in `[S7]` `arxiv:2612.13801v1`).

## 8. Final v1.0.0 Release-Blocker Live Verification (`e2e-v6-q1` & `e2e-v6-q4`)

| Metric | Q1 v5 (pre-fix) | Q1 v6 (v1.0.0 final) | Q4 v5 (pre-fix) | Q4 v6 (v1.0.0 final) |
|---|---|---|---|---|
| Wall Time | `414.8s` | `611.5s` | `351.9s` | `402.9s` |
| `Writer Status` | `completed_with_degradation` | **`completed`** | `completed_with_degradation` | **`completed`** |
| `Degraded Sections` | `2/5` | **`0/5`** | `1/5` | **`0/5`** |
| Error Stubs in Body | `2` | **`0`** | `1` | **`0`** |
| Empty Sections (`< 15` words) | — | **`[]`** (`216/633/42/371/598w`) | — | **`[]`** (`159/508/203/171/483w`) |
| Truncated Sections | `0` | **`0`** | `0` | **`0`** |
| `analyst_is_partial` | `false` | **`false`** | `false` | **`false`** |
| `validation_warnings` | `[]` | **`[]`** | `["Choose AI-assisted, Choose MiniMax Code"]` | **`[]`** |
| Accepted Sources Exposed | `17/17` | **`19/19`** | `22/22` | **`22/22`** |
| Clauses w/ 4+ Bundled Tags | `0/64` | **`0/94` (0.0%)** | `0/45` | **`0/99` (0.0%)** |
| Claims w/ Verified Doc Quote | `56/61` | **`74/74` (100.0%)** | `42/44` | **`48/48` (100.0%)** |
| Body Stats Verified (Engine) | `39/39` | **`46/46` (100.0%)** | `19/22` | **`43/43` (100.0%)** |
| Independent Pinpoint Stat Rate | `38/39` (97.4%) | **`41/42` (97.6%)\*** | `19/22` (86.4%) | **`43/43` (100.0%)** |
| Wrong-Source / Unverified Stats (Body) | `1` / `0` | **`1*` / `0`** | `0` / `3` | **`0` / `0`** |
| Removed to Audit Log Only | `0` (qualified) | **`4`** | `0` (qualified) | **`1`** |
| Invalid IDs / Rejected Cited | `0` / `0` | **`0` / `0`** | `0` / `0` | **`0` / `0`** |
| Exports (MD / PDF / BibTeX / CSV) | 50,167 / 19p / 17 / 61 | **62,771 / 23p / 19 (bal) / 74** | 45,977 / 18p / 22 / 44 | **53,996 / 19p / 22 (bal) / 48** |
| PDF Atkinson Warnings | `false` | **`false`** | `false` | **`false`** |

\* Q1 v6's sole automated table-cell mismatch (`200,000 tokens`) is in `Comparative Analysis` row line 15 (`| Context window scale | ... [[S3]]. | [[S3]] [[S4]] |`), where owning source `[[S4]]` is present in column 3 of the same row (and in prose lines 7, 42, 60, and 80).  
- Conservative audit-log removals: Q1 v6 moved 2 `contradicted: [[S#]]` table rows + 2 matching caveat sentences (4 total) to the audit log; Q4 v6 moved 1 Tier-5 meta-disclaimer sentence mentioning `[[S7]]` and `[[S9]]` to the audit log. Zero fabricated/unsupported statistics remain in either published report body.

## 9. Not Yet Executed / Blocked

- Live test of `openrouter` emergency fallback (blocked: no `OPENROUTER_API_KEY` supplied).
- Remote GitHub Actions CI run and remote cloud deployment (not pushed/deployed).
