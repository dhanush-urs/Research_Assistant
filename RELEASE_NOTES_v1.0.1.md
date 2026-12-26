# Research OS — v1.0.1 Release Notes

**Release Date:** 2026-12-26  
**Verified Commit:** `0d6f2a7e90e6c07d4d0bca0c3fbea79ab5848721`  
**Previous Baseline Tag:** `v1.0.0` (`423d8fc74fc0ad7c5998bc9e984fe56dda1c2822`, preserved untouched)  
**GitHub Actions CI:** [Run #51917766184](https://github.com/dhanush-urs/Research_Assistant/actions/runs/51917766184) — **`success`** (`backend` + `frontend`)

---

## What Changed in v1.0.1

Patch release fixing fresh-install and CI dependency resolution discovered immediately after tagging `v1.0.0`:

- **Declared `sqlalchemy[asyncio]` in `backend/requirements.txt`** (`0d6f2a7`): Ensures `greenlet` is installed automatically on clean Linux/macOS environments and GitHub Actions runners so `sqlalchemy.ext.asyncio` imports without requiring `--system-site-packages` or preinstalled `greenlet`.

No code, UI, architecture, model-routing, or data-format changes were made between `v1.0.0` and `v1.0.1`. See [RELEASE_NOTES_v1.0.0.md](https://github.com/dhanush-urs/Research_Assistant/blob/v1.0.1/RELEASE_NOTES_v1.0.0.md) for the complete platform overview, citation-integrity engine, verified live E2E metrics, security audit, and known limitations.

---

## Verification Evidence

| Check | Result |
|---|---|
| Clean isolated venv (`include-system-site-packages = false`) | Installed `greenlet 3.5.6`, `sqlalchemy 2.1.10`; **`177 passed, 6 warnings in 61.79s`** |
| GitHub Actions CI (`backend` job `#160517585246`) | **`success`** (`2m49s` — install + `pytest`) |
| GitHub Actions CI (`frontend` job `#160517585400`) | **`success`** (`35s` — install, Vitest, `tsc`, ESLint, production build) |
| Remote tags (`v1.0.0` preserved, `v1.0.1` created) | `v1.0.0` → `423d8fc`, `v1.0.1` → `0d6f2a7` |

### Note
- Both GitHub Actions jobs emitted a non-blocking GitHub runner deprecation warning noting `actions/checkout@v4`, `actions/setup-python@v5`, and `actions/setup-node@v4` target Node.js 20 and ran on Node.js 24.

---

## Quick Start

```bash
cp .env.example .env && chmod 600 .env
# Add NVIDIA_API_KEY, GEMINI_API_KEY, GROQ_API_KEY (optional: TAVILY_API_KEY, OPENROUTER_API_KEY, OPENALEX_EMAIL, CROSSREF_MAILTO)
./strt   # starts backend (:8000) with PREFER_DOTENV=1 and frontend (:3000)
```
