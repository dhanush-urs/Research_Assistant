# Multi-Agent Research Assistant MVP

A Multi-Agent Research Assistant built with FastAPI, LangGraph, and Next.js.

## Setup Instructions

### Prerequisites
- Python 3.11+
- Node.js 18+

### 1. Environment Variables
Copy `.env.example` to `.env` in the root directory and add your API keys:
```bash
cp .env.example .env
# Edit .env and add your API keys (see below)
```

**Required:**
- `NVIDIA_API_KEY` — Primary provider for all LLM tasks (Nemotron models)
- `TAVILY_API_KEY` — Web search API

**Optional (provide for better fallback coverage):**
- `GROQ_API_KEY` — Fallback provider for some tasks
- `OPENROUTER_API_KEY` — Additional model access
- `GEMINI_API_KEY` — Google Gemini models

**Never commit `.env` to version control.** It is already in `.gitignore`.

### 2. Backend Setup
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
# Run the backend server
uvicorn main:app --reload
```

### 3. Frontend Setup
```bash
cd frontend
npm install
# Run the development server
npm run dev
```

### Usage
The easiest way to run the application is to use the `strt` script from the root directory:
```bash
./strt
```

This will automatically start both the FastAPI backend and the Next.js frontend concurrently.
Open [http://localhost:3000](http://localhost:3000) in your browser. Enter a research topic and watch the agents work!

---

## Production Deployment

For production deployments:
1. **Use platform secret management** (GitHub Secrets, 1Password, HashiCorp Vault, AWS Secrets Manager, etc.)
2. **Never place provider secrets in `NEXT_PUBLIC_*` variables** — they are exposed to the browser
3. Backend reads provider keys from environment variables at startup
4. Ensure `.env` is not included in Docker images or deployment artifacts

---

## Architecture Overview

See `RESEARCH_OS_ARCHITECTURE.md` for detailed system architecture.
See `PROVIDER_ARCHITECTURE.md` for provider routing and fallback behavior.
