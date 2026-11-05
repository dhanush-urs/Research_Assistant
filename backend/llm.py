import os
import logging
from typing import Any, Optional
from config import settings
from routing.model_router import model_router
from providers.gemini import GeminiProvider
from providers.nvidia import NvidiaProvider
from providers.groq import GroqProvider

nvidia_api_key = settings.nvidia_api_key or os.getenv("NVIDIA_API_KEY")
nvidia_ultra_model = "nvidia/nemotron-3-ultra-550b-a55b"
nvidia_super_model = "nvidia/nemotron-3-super-120b-a12b"

gemini_api_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY")
gemini_model = settings.gemini_default_model

groq_api_key = settings.groq_api_key or os.getenv("GROQ_API_KEY")
groq_model = settings.groq_default_model

# Register NVIDIA providers FIRST (primary)
if nvidia_api_key:
    model_router.register_provider("nvidia", NvidiaProvider(nvidia_api_key, nvidia_ultra_model))
    model_router.register_provider("nvidia_super", NvidiaProvider(nvidia_api_key, nvidia_super_model))

# Register Groq provider (fallback)
if groq_api_key:
    model_router.register_provider("groq", GroqProvider(groq_api_key, groq_model))
else:
    logging.warning("GROQ_API_KEY not set - Groq provider not registered")

# Register fallback providers
if gemini_api_key:
    model_router.register_provider("gemini", GeminiProvider(gemini_api_key, gemini_model))

class LLMAdapter:
    def __init__(self, task: str, temperature: float = 0.0, max_retries: int = 1):
        self.task = task
        self.temperature = temperature
        self.max_retries = max_retries
        self.schema = None

    def with_structured_output(self, schema: Any):
        import copy
        new_adapter = copy.copy(self)
        new_adapter.schema = schema
        return new_adapter

    async def ainvoke(self, messages: list) -> Any:
        dict_messages = []
        for m in messages:
            if hasattr(m, 'type'):
                role = "user" if m.type == "human" else m.type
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
            max_retries=self.max_retries
        )

def get_llm(task_or_model: str, temperature: float = 0.0, max_retries: int = 1):
    mapping = {
        "PLANNER": "PLANNER",
        "REASONING": "REASONING",
        "CLAIM_EXTRACTION": "CLAIM_EXTRACTION",
        "FACT_CHECKING": "FACT_CHECKING",
        "RESEARCH_SYNTHESIS": "RESEARCH_SYNTHESIS",
        "WRITER": "WRITER",
        "REASONING": "REASONING",
        "FAST_EXTRACTION": "FAST_EXTRACTION",
        "FAST_EXTRACTION": "FAST_EXTRACTION",
        "SUMMARIZATION": "SUMMARIZATION",
        "REASONING": "REASONING"
    }
    
    task = mapping.get(task_or_model, task_or_model.upper())
    
    return LLMAdapter(task=task, temperature=temperature, max_retries=max_retries)