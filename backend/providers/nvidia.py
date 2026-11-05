import asyncio
import logging
import json
import re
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


def safe_parse_json(content: str) -> dict:
    """Parse JSON with multiple fallback strategies."""
    # Strategy 1: Direct parse
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass
    
    # Strategy 2: Extract JSON from markdown code blocks
    json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', content, re.DOTALL)
    if json_match:
        try:
            return json.loads(json_match.group(1))
        except json.JSONDecodeError:
            pass
    
    # Strategy 3: Find first complete JSON object
    brace_count = 0
    start_idx = None
    for i, char in enumerate(content):
        if char == '{':
            if brace_count == 0:
                start_idx = i
            brace_count += 1
        elif char == '}':
            brace_count -= 1
            if brace_count == 0 and start_idx is not None:
                try:
                    return json.loads(content[start_idx:i+1])
                except json.JSONDecodeError:
                    pass
    
    raise ValueError("Could not parse JSON from response")


class NvidiaProvider(LLMProvider):
    def __init__(self, api_key: str, default_model: str):
        super().__init__("NVIDIA")
        self.api_key = api_key
        self.default_model = default_model
        # NVIDIA's OpenAI-compatible endpoint
        self.base_url = "https://integrate.api.nvidia.com/v1"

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
                max_retries=0,
                timeout=timeout,
                max_tokens=max_tokens
            )

            lc_messages = []
            for m in messages:
                if m["role"] == "system":
                    lc_messages.append(SystemMessage(content=m["content"]))
                elif m["role"] == "user":
                    lc_messages.append(HumanMessage(content=m["content"]))
                elif m["role"] == "assistant":
                    lc_messages.append(AIMessage(content=m["content"]))

            # ALWAYS use base completion + manual JSON parsing
            # NVIDIA's structured output endpoint returns 404 for this model
            res = await llm.ainvoke(lc_messages)
            content = res.content
            
            if response_format:
                # Manual JSON parsing for structured output
                try:
                    data = safe_parse_json(content)
                    return response_format(**data)
                except Exception as e:
                    raise StructuredOutputError(f"Failed to generate structured output: {e}") from e
            else:
                return MockAIMessage(content=res.content)

        except Exception as e:
            error_str = str(e).lower()
            if "authentication" in error_str or "api key" in error_str or "401" in error_str:
                raise AuthenticationError(f"NVIDIA authentication failed: {e}") from e
            if "rate limit" in error_str or "429" in error_str:
                raise RateLimitError(f"NVIDIA rate limit exceeded: {e}") from e
            if "timeout" in error_str:
                raise TimeoutError(f"NVIDIA request timed out: {e}") from e
            # Don't wrap 503 as ProviderError - let it bubble up for retry
            if "503" in error_str or "service unavailable" in error_str or "overloaded" in error_str:
                raise ProviderError(f"NVIDIA service unavailable (503): {e}") from e
            raise ProviderError(f"NVIDIA generation failed: {e}") from e

    async def health_check(self) -> bool:
        if not self.api_key:
            return False
        try:
            await self.generate([{"role": "user", "content": "Hi"}], max_tokens=5, timeout=10)
            return True
        except Exception:
            return False