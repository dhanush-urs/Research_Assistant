# Research OS — Deployment Guide

## 1. Prerequisites

- Python **3.11+** (tested on **3.13.2**)
- Node.js **20+** (tested on **24.14.0**, npm **11.9.0**)

## 2. Local Development Setup

```bash
cp .env.example .env
chmod 600 .env
# Populate NVIDIA_API_KEY, GEMINI_API_KEY, GROQ_API_KEY (and optional OPENROUTER_API_KEY / TAVILY_API_KEY)
```

> Note: `./strt` automatically sets `PREFER_DOTENV=1` when `.env` exists so local dev uses `.env` even if a stale shell export (e.g. `~/.zshrc` `NVIDIA_API_KEY`) is present. Production container deployments without `PREFER_DOTENV=1` retain standard OS-env-wins precedence.

### Backend
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend
```bash
cd frontend
npm ci
npm run dev
```

Or launch both concurrently via `./strt`.

## 3. Production Notes

- **Backend:** Run behind a reverse proxy (Nginx/Caddy) with TLS, `proxy_buffering off;` for SSE (`X-Accel-Buffering: no` is already sent), request rate limiting, and `API_KEY_AUTH` set via platform secret manager.
- **Frontend:** Set `BACKEND_URL` in the Next.js server runtime environment (never put provider keys in `NEXT_PUBLIC_*`).
- **Storage:** Mount persistent volumes for `backend/data/` (SQLite DB + run artifacts) and `backend/storage/` (sessions + checkpoints).
- **Optional polite-pool academic metadata:** Set `OPENALEX_EMAIL` / `CROSSREF_MAILTO` in `.env` (no API key or payment required) to improve OpenAlex & Crossref rate limits.
- **Health checks:** Configure liveness on `GET /api/health` and readiness on `GET /api/ready`.
- **CI/CD:** `.github/workflows/ci.yml` runs backend `pytest` (with `HF_HUB_OFFLINE=1`, `177/177` verified locally) and frontend `vitest`, `tsc --noEmit`, `eslint`, and `next build` (`0` npm advisories). See [RELEASE_NOTES_v1.0.0.md](file:///Users/dhanushursmk/Desktop/untitled%20folder/Research_Assistant/RELEASE_NOTES_v1.0.0.md) for the v1.0.0 release summary and known limitations.

> **Disclosure:** This application has been verified locally (backend tests, frontend build, live provider tests, and local E2E run). It has **not** been deployed to a remote cloud environment.
