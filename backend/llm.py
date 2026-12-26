import copy
import logging
import os
from typing import Any

from config import settings
from providers.gemini import GeminiProvider
from providers.groq import GroqProvider
from providers.nvidia import NvidiaProvider
from providers.openrouter import OpenRouterProvider
from routing.model_router import model_router

logger = logging.getLogger(__name__)


def _clean_key(value: str) -> str:
    val = (value or "").strip()
    if not val or "dummy" in val.lower():
        return ""
    return val


def _warn_on_env_dotenv_mismatch() -> None:
    """Warn (without exposing any secret) when OS env shadows a different .env provider key."""
    try:
        from dotenv import dotenv_values
        from pathlib import Path

        root_env = Path(__file__).resolve().parent.parent / ".env"
        if not root_env.exists():
            return
        if os.getenv("PREFER_DOTENV", "").strip().lower() in ("1", "true", "yes"):
            return
        file_vals = dotenv_values(root_env)
        for key in ("NVIDIA_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "TAVILY_API_KEY"):
            os_val = (os.getenv(key) or "").strip()
            file_val = (file_vals.get(key) or "").strip()
            if os_val and file_val and os_val != file_val:
                logger.warning(
                    f"{key} in OS environment differs from .env (OS env takes precedence). "
                    "If you encounter HTTP 401/403, update your shell profile or start with PREFER_DOTENV=1 (./strt)."
                )
    except Exception:
        pass


def register_configured_providers() -> list[str]:
    """Register all configured, non-dummy LLM providers with the global ModelRouter."""
    _warn_on_env_dotenv_mismatch()
    registered: list[str] = []

    nvidia_api_key = _clean_key(settings.nvidia_api_key or os.getenv("NVIDIA_API_KEY", ""))
    if nvidia_api_key:
        model_router.register_provider("nvidia", NvidiaProvider(nvidia_api_key, settings.nvidia_default_model))
        registered.append(f"nvidia:{settings.nvidia_default_model}")
        if settings.nvidia_super_model:
            model_router.register_provider("nvidia_super", NvidiaProvider(nvidia_api_key, settings.nvidia_super_model))
            registered.append(f"nvidia_super:{settings.nvidia_super_model}")
    else:
        logger.warning("NVIDIA_API_KEY not set — NVIDIA providers not registered")

    gemini_api_key = _clean_key(settings.gemini_api_key or os.getenv("GEMINI_API_KEY", ""))
    if gemini_api_key:
        model_router.register_provider("gemini", GeminiProvider(gemini_api_key, settings.gemini_default_model))
        registered.append(f"gemini:{settings.gemini_default_model}")
    else:
        logger.warning("GEMINI_API_KEY not set — Gemini provider not registered")

    groq_api_key = _clean_key(settings.groq_api_key or os.getenv("GROQ_API_KEY", ""))
    if groq_api_key:
        model_router.register_provider("groq", GroqProvider(groq_api_key, settings.groq_default_model))
        registered.append(f"groq:{settings.groq_default_model}")
        if settings.groq_fast_model:
            model_router.register_provider("groq_fast", GroqProvider(groq_api_key, settings.groq_fast_model))
            registered.append(f"groq_fast:{settings.groq_fast_model}")
    else:
        logger.warning("GROQ_API_KEY not set — Groq providers not registered")

    openrouter_api_key = _clean_key(settings.openrouter_api_key or os.getenv("OPENROUTER_API_KEY", ""))
    if openrouter_api_key:
        model_router.register_provider(
            "openrouter",
            OpenRouterProvider(openrouter_api_key, settings.openrouter_default_model),
        )
        registered.append(f"openrouter:{settings.openrouter_default_model}")
    else:
        logger.info("OPENROUTER_API_KEY not set — OpenRouter emergency fallback not registered")

    return registered


register_configured_providers()


class LLMAdapter:
    def __init__(self, task: str, temperature: float = 0.0, max_retries: int = 2):
        self.task = task
        self.temperature = temperature
        self.max_retries = max_retries
        self.schema = None

    def with_structured_output(self, schema: Any):
        new_adapter = copy.copy(self)
        new_adapter.schema = schema
        return new_adapter

    async def ainvoke(self, messages: list) -> Any:
        dict_messages = []
        for m in messages:
            if hasattr(m, "type"):
                role = "user" if m.type == "human" else ("assistant" if m.type == "ai" else m.type)
                dict_messages.append({"role": role, "content": m.content})
            elif isinstance(m, dict):
                dict_messages.append(m)
            else:
                dict_messages.append({"role": "user", "content": str(m)})

        return await model_router.generate(
            task=self.task,
            messages=dict_messages,
            response_format=self.schema,
            temperature=self.temperature,
            max_retries=self.max_retries,
        )


def get_llm(task_or_model: str, temperature: float = 0.0, max_retries: int = 2):
    mapping = {
        "PLANNER": "PLANNER",
        "REASONING": "REASONING",
        "CLAIM_EXTRACTION": "CLAIM_EXTRACTION",
        "FACT_CHECKING": "FACT_CHECKING",
        "CLASSIFICATION": "CLASSIFICATION",
        "RESEARCH_SYNTHESIS": "RESEARCH_SYNTHESIS",
        "CONTRADICTION_ANALYSIS": "CONTRADICTION_ANALYSIS",
        "RESEARCH_GAP_ANALYSIS": "RESEARCH_GAP_ANALYSIS",
        "WRITER": "WRITER",
        "WRITER_FACTUAL": "WRITER_FACTUAL",
        "FAST_EXTRACTION": "FAST_EXTRACTION",
        "SUMMARIZATION": "SUMMARIZATION",
        "LIGHTWEIGHT": "LIGHTWEIGHT",
    }
    task = mapping.get(task_or_model.upper(), task_or_model.upper())
    return LLMAdapter(task=task, temperature=temperature, max_retries=max_retries)
