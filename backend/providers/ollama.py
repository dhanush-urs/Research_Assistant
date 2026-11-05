import asyncio
import logging
from typing import Any, Dict, List, Optional
from langchain_ollama import ChatOllama
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage

from .base import LLMProvider
from .errors import (
    ProviderError,
    AuthenticationError,
    RateLimitError,
    TimeoutError,
    StructuredOutputError,
)

logger = logging.getLogger(__name__)


class MockAIMessage:
    def __init__(self, content: str):
        self.content = content


class OllamaProvider(LLMProvider):
    def __init__(self, model: str = "gemma3:4b", base_url: str = "http://localhost:11434"):
        super().__init__("Ollama")
        self.model = model
        self.base_url = base_url

    async def generate(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
        response_format: Optional[Any] = None,
        timeout: Optional[int] = None,
        **kwargs
    ) -> Any:
        active_model = model or self.model

        try:
            llm = ChatOllama(
                base_url=self.base_url,
                model=active_model,
                temperature=temperature,
                timeout=timeout or 120,
                num_predict=max_tokens or 2048,
            )

            lc_messages = []
            for m in messages:
                if m["role"] == "system":
                    lc_messages.append(SystemMessage(content=m["content"]))
                elif m["role"] == "user":
                    lc_messages.append(HumanMessage(content=m["content"]))
                elif m["role"] == "assistant":
                    lc_messages.append(AIMessage(content=m["content"]))

            if response_format:
                structured_llm = llm.with_structured_output(response_format)
                try:
                    res = await structured_llm.ainvoke(lc_messages)
                    if isinstance(res, dict):
                        return response_format(**res)
                    return res
                except Exception as e:
                    raise StructuredOutputError(f"Failed to generate structured output: {e}") from e
            else:
                res = await llm.ainvoke(lc_messages)
                return MockAIMessage(content=res.content)

        except Exception as e:
            error_str = str(e).lower()
            if "timeout" in error_str:
                raise TimeoutError(f"Ollama request timed out: {e}") from e
            if "connection" in error_str or "refused" in error_str:
                raise ProviderError(f"Ollama connection refused. Is Ollama running? {e}") from e
            raise ProviderError(f"Ollama generation failed: {e}") from e

    async def health_check(self) -> bool:
        try:
            await self.generate([{"role": "user", "content": "Hi"}], max_tokens=5, timeout=10)
            return True
        except Exception:
            return False