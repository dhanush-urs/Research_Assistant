# Research OS — API Contract

Base URL (development): `http://127.0.0.1:8000` (proxied by Next.js at `http://localhost:3000/api/*`).

When `API_KEY_AUTH` is configured in `.env`, all `/api/*` endpoints except `/api/health` and `/api/ready` require `X-API-Key: <token>` or `Authorization: Bearer <token>` (compared in constant time via `hmac.compare_digest`).

Every response includes `X-Request-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.

## Observability

### `GET /api/health`
Returns liveness status and registered provider aliases (no secrets).

### `GET /api/ready`
Verifies SQLite DB initialization and presence of at least one registered LLM provider. Returns `200` when ready or `503` when degraded.

### `GET /api/providers`
Returns sanitized provider health, circuit-breaker state (`closed`, `cooldown`, `open`, `half_open`), cooldown remaining, request/failure/rate-limit/timeout counts, token totals, average latency, and search connector flags.

## Research Execution & SSE Streaming

### `POST /api/research/stream`
- Body: `{"query": string (3..10000 chars, trimmed/truncated to 2000 for prompt safety)}`
- Response: `text/event-stream`, header `X-Session-ID: <uuid>`
- Each SSE event carries `id: <event_id>` and JSON payload:
  - `type`: `state | progress | log | report | error | heartbeat | stream_end | stream_cancelled`
  - `event_id`: monotonically increasing integer
  - `session_id`: UUID string
  - `timestamp`: ISO-8601 UTC (`...Z`)
  - Heartbeat emitted independently every **15 seconds**
- Terminal states (`COMPLETED`, `FAILED`, `CANCELLED`) are monotonic and never revert to `RUNNING`.
- `report` event carries canonical `metrics`, `health`, `fact_check_stats`, `evidence_stats`, `extraction_stats`, `sources_stats`, `claim_stats`, `analysis_stats`, `consensus_stats`. Rendered Markdown `## Integrity Report` includes `Accepted Sources Exposed to Writer: X/N`, `Citation Entailment Audit` (audited clauses, verified/checked statistics, quote checks, spurious bundled tags pruned, repaired attributions, removed unsupported statements, and context/polarity caveats), and (when non-empty) `### Removed Unsupported Claims / Statistics (Audit Log)` holding statements removed from the main report body. `### Evidence Appendix` uses `[C#]` entries with verbatim `Supporting Passage [S#]` quotes when present in accepted evidence.

### `POST /api/research/{session_id}/cancel`
Signals explicit `USER_CANCELLED` termination for an active run.

### `GET /api/research/{session_id}/events?since=<event_id>`
Replays buffered SSE events emitted after `since` for reconnect/resume.

## Sessions & Exports

### `GET /api/sessions?q=<keyword>&project_id=<id>`
Lists saved research sessions sorted newest-first with optional keyword search and project filter.

### `GET /api/sessions/{session_id}`
Returns session record plus persisted `artifacts` from `backend/data/research_runs/{session_id}/` when present.

### `PATCH /api/sessions/{session_id}`
Body: `{"title"?: string, "project_id"?: string}`. Renames or assigns a session to a project workspace.

### `DELETE /api/sessions/{session_id}`
Safely validates `session_id` and removes session from JSON storage, SQLite `research_sessions`, SQLite `memory_chunks` matching `session_id`, and checkpoints directory.

### Next.js Proxy Routes (`frontend/app/api/*`)
All proxy routes honor `process.env.BACKEND_URL || "http://127.0.0.1:8000"`:
- `GET /api/providers`
- `POST /api/research/stream` (forwards `req.signal` and `X-Session-ID`)
- `POST /api/research/[id]/cancel`
- `GET /api/sessions` (forwards query string)
- `GET|PATCH|DELETE /api/sessions/[id]`
- `GET /api/sessions/[id]/export`
- `POST /api/sessions/[id]/chat`
- `POST /api/sessions/[id]/hypotheses`

### `POST /api/sessions/import`
Imports a validated JSON session record (`query`, optional `id`, `title`, `report`, `metadata`).

### `GET /api/sessions/{session_id}/export?format=md|json|csv|bibtex|pdf|docx`
Streams downloadable artifact with appropriate `Content-Type` and `Content-Disposition`.

## Advanced Research & Memory

### `POST /api/sessions/{session_id}/chat`
Body: `{"question": string}`. Answers strictly from the session's persisted evidence with inline `[[S#]]` citations (invalid citations stripped).

### `POST /api/sessions/{session_id}/hypotheses`
Generates proposed hypotheses, proposed experiments (explicitly labeled `proposed_hypothesis` / `proposed_experiment` with disclaimer), and recommended datasets/benchmarks.

### `GET /api/memory/search?q=<query>&project_id=<id>&session_id=<id>&top_k=8`
TF-IDF cosine search across SQLite `memory_chunks`, isolated by optional `project_id` / `session_id`.
