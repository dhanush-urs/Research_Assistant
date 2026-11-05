import asyncio
import logging
from typing import Any, Dict, List, Optional
from langchain_openai import ChatOpenAI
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

class GeminiProvider(LLMProvider):
    def __init__(self, api_key: str, default_model: str):
        super().__init__("Gemini")
        self.api_key = api_key
        self.default_model = default_model
        # Use Google's OpenAI-compatible endpoint
        self.base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"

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
        active_model = model or self.default_model
        
        try:
            llm = ChatOpenAI(
                base_url=self.base_url,
                api_key=self.api_key,
                model=active_model,
                temperature=temperature,
                max_retries=0, # Handled by router/provider wrapper
                timeout=timeout,
                max_tokens=max_tokens
            )
            
            # Convert dict messages to LangChain messages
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
            if "authentication" in error_str or "api key" in error_str or "401" in error_str:
                raise AuthenticationError(f"Gemini authentication failed: {e}") from e
            if "rate limit" in error_str or "429" in error_str:
                raise RateLimitError(f"Gemini rate limit exceeded: {e}") from e
            if "timeout" in error_str:
                raise TimeoutError(f"Gemini request timed out: {e}") from e
            raise ProviderError(f"Gemini generation failed: {e}") from e

    async def health_check(self) -> bool:
        if not self.api_key:
            return False
        try:
            # Simple ping
            await self.generate([{"role": "user", "content": "Hi"}], max_tokens=5, timeout=5)
            return True
        except Exception:
            return False
