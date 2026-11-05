# Provider Architecture Documentation

## Overview

The multi-agent research pipeline uses a **Model Router** abstraction to decouple agents from specific LLM providers. This enables seamless failover, cost optimization, and provider-agnostic agent development.

---

## Provider Hierarchy

```
┌─────────────────────────────────────────────────────────────┐
│                      MODEL ROUTER                           │
│  (Task → Provider mapping, fallback chain, telemetry)       │
└──────────────────────────┬──────────────────────────────────┘
                           │
         ┌─────────────────┼─────────────────┐
         ▼                 ▼                 ▼
    ┌─────────┐       ┌─────────┐       ┌─────────┐
    │  Ollama │       │  NVIDIA │       │  NVIDIA │
    │(Primary)│       │(Fallback)│      │(Fallback)│
    │Gemma3:4b│       │Nemotron3│      │Nemotron3│
    │         │       │Ultra    │      │Super    │
    └─────────┘       └─────────┘       └─────────┘
```

---

## Provider Details

### 1. Ollama (Primary) — Gemma3:4b
- **Endpoint**: `http://localhost:11434` (local)
- **Model**: `gemma3:4b` (4B parameters)
- **Capabilities**: Chat, structured output, streaming
- **Rate Limit**: 5 req/sec (configurable)
- **Latency**: ~5s per request (varies with concurrency)
- **Cost**: Free (local)
- **Reliability**: High (local, no network dependency)

**Configuration**:
```python
# backend/providers/ollama.py
OllamaProvider(model="gemma3:4b", base_url="http://localhost:11434")
```

**Registered as**: `ollama` (primary for all tasks)

---

### 2. NVIDIA Nemotron 3 Ultra 550B — `nvidia/nemotron-3-ultra-550b-a55b`
- **Endpoint**: `https://integrate.api.nvidia.com/v1` (OpenAI-compatible)
- **Model**: `nvidia/nemotron-3-ultra-550b-a55b`
- **Capabilities**: Chat, structured output, streaming, reasoning
- **Rate Limit**: Varies (429 under load)
- **Latency**: ~1-5s per request
- **Cost**: Pay-per-token (NVIDIA API)
- **Reliability**: Medium (503/429 under load)

**Configuration**:
```python
# backend/providers/nvidia.py
NvidiaProvider(api_key, model="nvidia/nemotron-3-ultra-550b-a55b", base_url="https://integrate.api.nvidia.com/v1")
```

**Registered as**: `nvidia` (fallback for all tasks)

---

### 3. NVIDIA Nemotron 3 Super 120B — `nvidia/nemotron-3-super-120b-a12b`
- **Endpoint**: Same as Ultra
- **Model**: `nvidia/nemotron-3-super-120b-a12b`
- **Capabilities**: Same as Ultra, smaller/faster
- **Registered as**: `nvidia_super` (fallback)

---

## Model Router Architecture

### Task Profiles (`backend/routing/model_router.py`)

```python
PROFILES = {
    "PLANNER": TaskProfile(
        primary_provider="ollama",
        fallback_providers=["nvidia", "nvidia_super"],
        timeout=300,
    ),
    "REASONING": TaskProfile(
        primary_provider="ollama",
        fallback_providers=["nvidia", "nvidia_super"],
        timeout=300,
    ),
    "RESEARCH_SYNTHESIS": TaskProfile(
        primary_provider="ollama",
        fallback_providers=["nvidia", "nvidia_super"],
        timeout=600,
    ),
    "CLAIM_EXTRACTION": TaskProfile(
        primary_provider="ollama",
        fallback_providers=["nvidia", "nvidia_super"],
        timeout=600,
    ),
    "FACT_CHECKING": TaskProfile(
        primary_provider="ollama",
        fallback_providers=["nvidia", "nvidia_super"],
        timeout=300,
    ),
    "WRITER": TaskProfile(
        primary_provider="ollama",
        fallback_providers=["nvidia", "nvidia_super"],
        timeout=600,
    ),
    # ... all tasks use ollama primary
}
```

### Routing Logic (`ModelRouter.generate()`)

```python
async def generate(self, task, messages, response_format, temperature, max_retries):
    profile = PROFILES.get(task, PROFILES["REASONING"])
    providers_to_try = [profile.primary_provider] + profile.fallback_providers
    providers_to_try = [p for p in providers_to_try if p in self.providers]
    
    for provider_name in providers_to_try:
        provider = self.providers[provider_name]
        for attempt in range(2):  # 2 attempts per provider
            try:
                result = await provider.generate(...)
                return result
            except Exception as e:
                # Short backoff: 3s for 503, 5s for 429, 2s otherwise
                if attempt < 1:
                    wait_time = 3 if is_unavailable else 5 if is_rate_limit else 2
                    await asyncio.sleep(wait_time)
                else:
                    break  # Try next provider
    
    raise ProviderError("All providers failed")
```

---

## Agent → Task Mapping

| Agent | Task Profile | Provider |
|-------|-------------|----------|
| Planner | PLANNER | ollama → nvidia |
| Intent Resolver | REASONING | ollama → nvidia |
| Mapper | REASONING | ollama → nvidia |
| Search | (none) | — |
| Extractor | (none) | — |
| Fact Checker | FACT_CHECKING | ollama → nvidia |
| Claim Extractor | CLAIM_EXTRACTION | ollama → nvidia |
| Claim Verifier | (none) | Local embeddings |
| Evidence Graph | RESEARCH_SYNTHESIS | ollama → nvidia |
| Consensus | RESEARCH_SYNTHESIS | ollama → nvidia |
| Analyst | RESEARCH_SYNTHESIS | ollama → nvidia |
| Writer | WRITER | ollama → nvidia |

---

## LLM Adapter (`backend/llm.py`)

Agents use `LLMAdapter` which wraps the model router:

```python
class LLMAdapter:
    def __init__(self, task: str, temperature: float = 0.0):
        self.task = task
        self.temperature = temperature
        self.schema = None

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    async def ainvoke(self, messages):
        dict_messages = convert_to_dict(messages)
        return await model_router.generate(
            task=self.task,
            messages=dict_messages,
            response_format=self.schema,
            temperature=self.temperature,
        )
```

**Usage in agents**:
```python
llm = get_llm("CLAIM_EXTRACTION", temperature=0.0)
response = await llm.ainvoke([HumanMessage(content=prompt)])
```

---

## Provider Initialization (`backend/llm.py`)

```python
# Register providers in priority order
if nvidia_api_key:
    model_router.register_provider("nvidia", NvidiaProvider(nvidia_api_key, nvidia_ultra_model))
    model_router.register_provider("nvidia_super", NvidiaProvider(nvidia_api_key, nvidia_super_model))

# Ollama primary (always available if running)
try:
    model_router.register_provider("ollama", OllamaProvider())
except Exception as e:
    logger.warning(f"Failed to register Ollama: {e}")

# Gemini fallback (if API key provided)
if gemini_api_key:
    model_router.register_provider("gemini", GeminiProvider(gemini_api_key, gemini_model))
```

---

## Fallback Behavior

### Retry Policy
| Error Type | Wait Time | Max Attempts |
|------------|-----------|--------------|
| 503 Service Unavailable | 3s | 2 per provider |
| 429 Rate Limited | 5s | 2 per provider |
| Other | 2s | 2 per provider |

### Fallback Chain
1. Try primary provider (Ollama) × 2 attempts
2. Try first fallback (NVIDIA Ultra) × 2 attempts
3. Try second fallback (NVIDIA Super) × 2 attempts
4. Raise `ProviderError` if all exhausted

### Circuit Breaker (Implicit)
- Provider failures logged with telemetry
- Fail-fast to next provider after 2 attempts
- No automatic retry of failed provider in same request

---

## Telemetry & Observability

### Events Emitted
```python
# On provider attempt
logger.info(f"[TELEMETRY] providers_to_try for {task}: {providers_to_try}")

# On success
logger.info(f"[TELEMETRY] SUCCESS task={task} provider={provider_name} latency_ms={latency} retry={attempt}")

# On failure
logger.warning(f"Provider {provider_name} failed attempt {attempt}: {e}")
```

### Metrics Tracked
- Total inferences per provider
- Tokens consumed
- Cost (USD)
- Success/failure rates
- Latency distribution

---

## Configuration

### Environment Variables (`.env`)
```bash
# Required
NVIDIA_API_KEY=nvapi-xxx          # NVIDIA Nemotron
TAVILY_API_KEY=tvly-xxx           # Search

# Optional
GROQ_API_KEY=gsk-xxx              # Removed (unreliable)
GEMINI_API_KEY=xxx                # Not configured
OPENROUTER_API_KEY=xxx            # Removed (unreliable)
```

### Model Defaults (`backend/config.py`)
```python
nvidia_default_model = "nvidia/nemotron-3-ultra-550b-a55b"
nvidia_super_model = "nvidia/nemotron-3-super-120b-a12b"
# Ollama model hardcoded in provider: "gemma3:4b"
```

---

## Adding a New Provider

1. **Create provider class** (`backend/providers/new_provider.py`):
```python
class NewProvider(LLMProvider):
    async def generate(self, messages, model=None, temperature=0.0, max_tokens=None, response_format=None, timeout=None):
        # Implement provider-specific logic
        pass
    
    async def health_check(self) -> bool:
        # Implement health check
        pass
```

2. **Register in `llm.py`**:
```python
if new_api_key:
    model_router.register_provider("new_provider", NewProvider(new_api_key, default_model))
```

3. **Add to profiles** (`model_router.py`):
```python
"NEW_TASK": TaskProfile(
    primary_provider="new_provider",
    fallback_providers=["ollama", "nvidia"],
    timeout=300,
),
```

4. **Add task mapping** (`llm.py`):
```python
"NEW_TASK": "NEW_TASK",
```

---

## Troubleshooting

### Common Issues

| Symptom | Cause | Solution |
|---------|-------|----------|
| "All providers failed" | All providers down | Check Ollama running, NVIDIA API key valid |
| 503 from NVIDIA | Service overloaded | Falls back to Ollama automatically |
| 429 from NVIDIA | Rate limited | Reduce concurrency, increase backoff |
| Ollama slow | Model loading | Keep Ollama warm, use smaller model |
| "No fact check output" | Context key mismatch | Use `fact_checker` key in workflow_plugin |

### Debug Commands
```bash
# Test Ollama
curl http://localhost:11434/api/generate -d '{"model":"gemma3:4b","prompt":"hi"}'

# Test NVIDIA
python -c "from providers.nvidia import NvidiaProvider; from config import settings; import asyncio; p=NvidiaProvider(settings.nvidia_api_key, settings.nvidia_default_model); print(asyncio.run(p.generate([{'role':'user','content':'hi'}], max_tokens=10)))"

# Test Model Router
python -c "from llm import model_router; import asyncio; print(asyncio.run(model_router.generate('PLANNER', [{'role':'user','content':'hi'}]))"
```

---

## Future Enhancements

1. **Batch Prompting**: Combine multiple fact-check relevance checks into single LLM call
2. **Provider Health Checks**: Periodic health checks with automatic failover
3. **Cost Tracking**: Per-request cost accumulation with budget alerts
4. **Model Selection**: Dynamic model selection based on task complexity
5. **Caching**: Semantic caching for repeated queries
6. **Streaming**: Full streaming support for all providers