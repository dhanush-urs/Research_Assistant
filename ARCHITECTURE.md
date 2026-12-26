# Research OS — Production Architecture

## 1. Overview

Research OS is a modular, plugin-based autonomous multi-agent research platform built with **FastAPI**, **LangGraph**, **SQLAlchemy/SQLite**, **SentenceTransformers**, and **Next.js 16 (React 19 + TypeScript + Tailwind CSS)**.

## 2. Production Execution Map

```text
User Query (Next.js UI — 6 Tabs + Session History Drawer)
  → POST /api/research/stream (Next.js Node Proxy → FastAPI + timing-safe API_KEY_AUTH)
  → EventSourceResponse (independent 15s heartbeat + event_id + X-Session-ID)
  → backend/graph/workflow_plugin.py::run_workflow()
      ├── AgentRegistry (idempotent registration via register_agents())
      ├── planner            [PLANNER → nvidia → nvidia_super → groq → gemini → openrouter]
      ├── intent_resolver    [CLASSIFICATION → gemini → groq_fast → nvidia_super → openrouter]
      ├── mapper             [LIGHTWEIGHT → groq_fast (10 RPM) → gemini → nvidia_super → openrouter]
      ├── search             [Tavily (optional) + Free Web (Wikipedia/HN/DDG, cached) + Academic (arXiv/OpenAlex/Crossref/S2/PubMed, paced+cached+retry)]
      ├── extractor          [SSRF-safe HTML/PDF fetch, byte cap, bounded Semaphore(6), asyncio.to_thread]
      ├── fact_checker       [Credibility/freshness scoring + FACT_CHECKING relevance + diversity + dedup]
      ├── (conditional edge: passed == 0 → validation_gate; else → claim_extractor)
      ├── claim_extractor    [Strict passed-only filter, parallel chunks Semaphore(4), partial preservation]
      ├── claim_verifier     [Lazy all-MiniLM-L6-v2 off event loop, conflict checks, verification states]
      ├── evidence_graph     [Full URLs, SHA-256 stable IDs, zero-vector-safe silhouette clustering, SQLite UPSERT + commit]
      ├── consensus          [Root-domain diversity, confidence gating, Semaphore(4) RESEARCH_SYNTHESIS]
      ├── analyst            [Bounded batches (5/batch, Semaphore(2)), atomic checkpoints, provider-aware timeout]
      ├── validation_gate    [Canonical metrics reconciliation + completeness checks]
      └── writer             [ClaimEvidenceRecord index, TF-IDF retrieval + token-aware batching (all N accepted sources), Semaphore(4), empty-output failover + alternate profile + deterministic grounded fallback, finish_reason continuation, unsupported-stat removal to Integrity audit log, directive-clean full-corpus entity validation, CitationEngine]
```

## 3. Core Platform Subsystem Usage

| Module | Production Status | Role |
|---|---|---|
| `core/agent_plugin.py` | Active | Base interface (`AgentPlugin`, `AgentInput`, `AgentOutput`) for all 11 agent plugins |
| `core/agent_registry.py` | Active | Idempotent lifecycle + execution tracking for all 11 agent plugins |
| `core/plugin.py` | Active | `PluginConfig`, `PluginMetadata`, `PluginHealth`, `PluginStatus`, `Permission` |
| `core/event_bus.py` | Active | In-process pub/sub bus passed into `AgentRegistry` |
| `core/plugin_registry.py` | Active | Base class of `AgentRegistry` |
| `core/model_plugin.py`, `core/model_registry.py` | Unused in production | Parallel abstraction superseded by `routing/model_router.py` |
| `core/tool_plugin.py`, `core/tool_registry.py` | Unused in production | Reserved for future tool-plugin migration |
| `core/service_container.py`, `core/workflow_engine.py`, `core/health_monitor.py`, `core/permissions.py`, `core/config.py` | Unused in production | Scaffolded core abstractions (unit-tested); runtime uses FastAPI + LangGraph + `backend/config.py` |

## 4. Legacy vs Production Split

- **Production workflow:** `backend/graph/workflow_plugin.py` (imported by `backend/api/routes.py`)
- **Production agents:** `backend/agents/*_plugin.py` + `backend/agents/consensus_engine.py`
- **Archived legacy v1 (`backend/archive/legacy_v1/`):** 20 unreferenced files archived in Phase 3 (`graph/workflow.py`, 13 legacy `agents/*.py`, 6 `engine/*.py`) with zero production imports (`test_production_code_has_zero_archive_imports` verified).

## 5. Model Routing Architecture

Configured via `backend/config.py`, `backend/llm.py`, `backend/routing/model_router.py`, and shared OpenAI-compatible helper `backend/providers/openai_compat.py`.

| Task Profile | Primary | Fallback Chain | Timeout | Max Tokens |
|---|---|---|---|---|
| `PLANNER` / `REASONING` | `nvidia` (`nvidia/nemotron-3.5-super-vl-120b-a12b`) | `nvidia_super` → `groq` → `gemini` → `openrouter` | 120s | 4096 |
| `RESEARCH_SYNTHESIS` | `nvidia` | `nvidia_super` → `groq` → `gemini` → `openrouter` | 180s | 6000 |
| `CONTRADICTION_ANALYSIS` / `RESEARCH_GAP_ANALYSIS` | `nvidia` | `nvidia_super` → `groq` → `gemini` → `openrouter` | 120s | 4096 |
| `WRITER` | `nvidia` | `nvidia_super` → `groq` → `gemini` → `openrouter` | 180s | 8000 |
| `WRITER_FACTUAL` | `nvidia` | `nvidia_super` → `groq` → `gemini` → `openrouter` | 180s | 6000 |
| `CLAIM_EXTRACTION` | `gemini` (`gemini-3.5-flash-lite`) | `groq_fast` → `nvidia_super` → `groq` → `nvidia` → `openrouter` | 120s | 6000 |
| `FAST_EXTRACTION` / `SUMMARIZATION` | `gemini` | `groq_fast` → `nvidia_super` → `groq` → `openrouter` | 90–120s | 3072 |
| `CLASSIFICATION` / `FACT_CHECKING` | `gemini` | `groq_fast` → `nvidia_super` → `groq` → `nvidia` → `openrouter` | 60–90s | 512 |
| `LIGHTWEIGHT` | `groq_fast` (`openai/gpt-oss-20b`, **10 RPM / 7500 TPM / 6s delay**) | `gemini` → `nvidia_super` → `openrouter` | 60s | 512 |

> Note: `nvidia/nemotron-3-ultra-550b-a55b` returned HTTP 404 ("Not found for account") and `nvidia/nemotron-3-super-120b-a12b` returned HTTP 410 Gone (EOL 2026-10-03) during live verification. Override `NVIDIA_DEFAULT_MODEL` / `NVIDIA_SUPER_MODEL` in `.env` if enabled later.
