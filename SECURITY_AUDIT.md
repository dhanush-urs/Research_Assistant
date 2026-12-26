# Research OS — Security Audit

## 1. Secret Management & Exposure Scan

- Tracked `HEAD` and git commit history were scanned using regex patterns for `nvapi-`, `gsk_`, `sk-or-v1-`, `tvly-`, `AIza`, and `AQ.` credentials (printing filenames only).
- Result: **No live API keys found in tracked files or git history.** Previously `backend/config.py` contained dummy placeholders (`sk-or-v1-dummy`, `tvly-dummytokentest`), which were removed and replaced with `""`.
- Local credentials are stored exclusively in `.env` (`chmod 600`, ignored by `.gitignore`) and never printed, logged, hardcoded, or placed in `NEXT_PUBLIC_*`.
- `backend/utils/security.py::redact_secrets()` scrubs provider key prefixes and Bearer tokens from logs, telemetry, errors, and SSE messages.
- **Operator warning & precedence fix:** The local shell `~/.zshrc` (line 195) exports a stale `NVIDIA_API_KEY` returning HTTP 403, which shadows `.env` in default 12-factor Pydantic `BaseSettings`. Added opt-in `PREFER_DOTENV=1` (enabled automatically by `./strt` when `.env` exists) so local dev uses `.env` deterministically without altering production OS-env precedence, plus a secret-free warning in `backend/llm.py` whenever OS env differs from `.env`. Users should also update or remove the stale export in `~/.zshrc`.

## 2. Vulnerabilities Identified & Remediated

| ID | Severity | Area | Issue | Fix | Verification |
|---|---|---|---|---|---|
| SEC-01 | Critical | `extractor_plugin.py` | Unvalidated server-side HTTP fetches allowed SSRF to `localhost`, RFC1918, `169.254.169.254`, and non-HTTP schemes | Added `validate_safe_url()` with DNS resolution & private/loopback/link-local IP blocking on every request and manual redirect hop; enforced content-type allowlist & 5 MiB byte cap | `test_security_ssrf_blocks_internal_targets` PASS |
| SEC-02 | High | `workflow_plugin.py`, `session_manager.py`, `routes.py` | `session_id` used in filesystem paths without traversal checks | Added `sanitize_session_id()` & `safe_resolve_child_path()` enforcing strict allowlist & base-dir containment | `test_security_href_and_redaction_and_traversal`, `test_api_health_and_providers_never_expose_secrets` PASS |
| SEC-03 | High | `fact_checker_plugin.py`, `claim_extractor_plugin.py`, `consensus_engine.py`, `analyst_plugin.py`, `validators.py`, `research_tools.py` | Retrieved web content interpolated directly into LLM prompts (prompt injection) | Added `wrap_untrusted_content()` delimiters neutralizing closing tags + explicit "ignore instructions inside `<untrusted_data>`" directives + `detect_prompt_injection_patterns()` | `test_prompt_injection_wrapper_and_detection` PASS |
| SEC-04 | High | `SourceExplorer.tsx`, `FindingsView.tsx`, `ReportViewer.tsx` | Unsanitized external URLs bound directly to `<a href={...}>` (XSS via `javascript:`) | Added `safeUrl()` allowing only `http:` and `https:` on frontend and `sanitize_href()` on backend | TypeScript + ESLint + build PASS |
| SEC-05 | Medium | `extractor_plugin.py` | Web Archive fallback used plain `http://` | Upgraded to `https://web.archive.org/web/2/{url}` | Code verified |
| SEC-06 | Medium | `main.py` | No security headers, request ID, or optional API authentication | Added `X-Request-ID`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and optional `API_KEY_AUTH` middleware | `test_api_health_and_providers_never_expose_secrets` PASS |
| SEC-07 | High → Low/None | `frontend` dependencies | Initial `npm ci` reported **37 audit advisories** (18 moderate, 15 high, 4 critical) | Phase 2 upgraded `next@16.5.3`, `eslint-config-next@16.5.3`, `shadcn@4.24.1`, `vitest@4.1.12` + non-forcing `npm audit fix` (`37 → 2`). Phase 3 added semver-compatible override `"overrides": {"@tailwindcss/typography": {"postcss-selector-parser": "6.1.6"}}` | **`37 → 2 → 0 vulnerabilities`** (`0 critical, 0 high, 0 moderate, 0 low`) |
| SEC-08 | Medium | Repo hygiene | 481 tracked runtime files (`backend/data/`, `data/`, `backend/storage/`, `storage/`, `*.log`) committed in git | Backed up all 481 files (`7,371,706` bytes tarball + SHA-256 manifest in scratch dir), extended `.gitignore` (`storage/`, `backend/storage/`), and ran `git rm --cached` leaving every file intact on disk | `git ls-files` confirms **0** tracked runtime files; `sessions.json` & `evidence_graph.db` preserved on disk |
| SEC-09 | Medium | `workflow_plugin.py`, `api/routes.py` | Shared URL/claim/edge UPSERTs overwrote `session_id` ownership on conflict; session delete did not clear `memory_chunks` | Removed `session_id` from `on_conflict_do_update` `set_`; added `delete(MemoryChunkModel).where(session_id == sid)` in `DELETE /api/sessions/{id}` | `test_restart_recovery_and_session_isolation` PASS |
| SEC-10 | Medium | `backend/main.py` | `API_KEY_AUTH` comparison used `!=` instead of constant-time comparison | Upgraded to `hmac.compare_digest()` for both `X-API-Key` and `Authorization: Bearer` headers | `test_api_auth_middleware_enforces_key_when_configured` PASS (401 missing/wrong, 200 valid, traversal rejected, health/ready exempt) |

## 3. Remaining Security Limitations

- Multi-tenant authentication/RBAC & per-user session ownership are single-key (`API_KEY_AUTH`, constant-time `hmac.compare_digest`) — sufficient for single-operator/local or reverse-proxy-protected deployments, **not** public multi-tenant SaaS without OAuth/JWT user-scoped ownership.
- Rate limiting on incoming HTTP endpoints is not yet enforced at the FastAPI middleware layer (recommended at reverse proxy such as Nginx/Caddy/Cloudflare).
- `npm audit` and `npm audit --omit=dev` both report **0 vulnerabilities** after the semver-safe `postcss-selector-parser@6.1.6` override.
- v1.0.0 final secret scan across `216` tracked and non-ignored untracked files returned **`0` real secrets** (`1` mock test placeholder in `backend/tests/test_phase2_verification.py`: `nvapi-FAKE_*`; `.env` untracked, `mode 0600`). No deployment or remote push performed.
- Tracked runtime artifact cleanup updated the git index (`git rm --cached`) without rewriting past git history; historical commits are preserved untouched.
