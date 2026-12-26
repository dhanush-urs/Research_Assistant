# Research OS (Research Assistant) — v1.0.0

An autonomous multi-agent research platform built with **FastAPI**, **LangGraph**, **SQLAlchemy/SQLite**, **SentenceTransformers**, and **Next.js 16 (React 19 + TypeScript + Tailwind CSS)**.

Research OS turns complex research questions into structured, verifiable, evidence-backed reports with sentence- and claim-level citation integrity, full-corpus evidence retrieval, interactive Evidence Graph exploration, Session History management, follow-up Q&A, explicitly labeled hypotheses/experiments, and 6 export formats (`MD`, `PDF`, `DOCX`, `CSV`, `JSON`, `BibTeX`).

---

## Setup Instructions

### Prerequisites
- Python **3.11+** (tested on **3.13.2**)
- Node.js **20+** (tested on **24.14.0**, npm **11.9.0**)

### 1. Environment Variables
Copy `.env.example` to `.env` in the repository root and populate your free-tier API keys:

```bash
cp .env.example .env
chmod 600 .env
```

**LLM Providers (free-tier defaults verified in v1.0.0):**
- `NVIDIA_API_KEY` — Primary reasoning, planning, analysis & report writing (`nvidia/nemotron-3.5-super-vl-120b-a12b`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`)
- `GEMINI_API_KEY` — Document processing, classification & claim extraction (`gemini-3.5-flash-lite`)
- `GROQ_API_KEY` — Reasoning fallback & lightweight high-speed tasks (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`)
- `OPENROUTER_API_KEY` *(optional)* — Emergency fallback (`nvidia/nemotron-3-ultra-550b-a55b:free`)

**Search & Optional Settings:**
- `TAVILY_API_KEY` *(optional)* — General web search. When unset, Research OS runs free unauthenticated web connectors (`Wikipedia`, `HN Algolia`, `DuckDuckGo Instant Answer`) plus official academic connectors (`arXiv`, `OpenAlex`, `Crossref`, `Semantic Scholar`, `PubMed`).
- `OPENALEX_EMAIL` / `CROSSREF_MAILTO` *(optional)* — Polite-pool contact email for better academic rate limits (no API key required).
- `API_KEY_AUTH` *(optional)* — Constant-time bearer / `X-API-Key` guard for protected deployments.

> **Never commit `.env` to version control.** It is listed in `.gitignore`.  
> Local dev via `./strt` sets `PREFER_DOTENV=1` automatically when `.env` exists so stale shell exports do not shadow `.env`. Production deployments retain standard OS-env precedence.

### 2. Backend Setup
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt          # add requirements-dev.txt for pytest
uvicorn main:app --reload --port 8000
```

### 3. Frontend Setup
```bash
cd frontend
npm ci
npm run dev
```

### Quick Start (Both Servers)
```bash
./strt
```

Open [http://localhost:3000](http://localhost:3000) in your browser. Health endpoints are exposed at `GET http://127.0.0.1:8000/api/health` and `GET http://127.0.0.1:8000/api/ready`.

---

## Testing

```bash
# Backend (offline regression suite — 177 tests)
cd backend && HF_HUB_OFFLINE=1 ./venv/bin/python3 -m pytest -q --tb=short

# Frontend checks
cd frontend && npx vitest run && npx tsc --noEmit && npm run lint && npm run build
```

---

## Production Deployment

1. **Use platform secret management** (GitHub Secrets, 1Password, HashiCorp Vault, AWS Secrets Manager, etc.).
2. **Never place provider secrets in `NEXT_PUBLIC_*` variables** — they are exposed to the browser.
3. Mount persistent storage for `backend/data/` and `backend/storage/`, run behind TLS with `proxy_buffering off;` for SSE, configure `API_KEY_AUTH`, and check `GET /api/health` / `GET /api/ready`.
4. See [DEPLOYMENT.md](DEPLOYMENT.md) and [SECURITY_AUDIT.md](SECURITY_AUDIT.md) for full details.

---

## Documentation

- [RELEASE_NOTES_v1.0.0.md](RELEASE_NOTES_v1.0.0.md) — v1.0.0 release summary, verified metrics, and known limitations
- [ARCHITECTURE.md](ARCHITECTURE.md) — Production LangGraph pipeline, plugin registry, and model routing
- [API_CONTRACT.md](API_CONTRACT.md) — FastAPI endpoints, SSE contract, and Next.js proxy routes
- [DATA_MODEL.md](DATA_MODEL.md) — SQLite schema, JSON persistence, and canonical metrics contract
- [FEATURE_MATRIX.md](FEATURE_MATRIX.md) — Subsystem implementation and verification status
- [AUDIT_REPORT.md](AUDIT_REPORT.md) — Complete defect inventory and root-cause remediation log
- [TEST_REPORT.md](TEST_REPORT.md) — Automated, Playwright, and real-provider E2E test evidence
- [SECURITY_AUDIT.md](SECURITY_AUDIT.md) — Secret scan, SSRF/XSS/prompt-injection/dependency hardening
- [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) & [CHANGELOG.md](CHANGELOG.md) — Phase plan and changelog
