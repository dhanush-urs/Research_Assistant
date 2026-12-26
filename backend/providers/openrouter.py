import logging
from typing import Any, Dict, List, Optional

from .base import LLMProvider
from .errors import AuthenticationError
from .openai_compat import invoke_openai_compatible

logger = logging.getLogger(__name__)


class OpenRouterProvider(LLMProvider):
    def __init__(self, api_key: str, default_model: str):
        super().__init__("OpenRouter")
        self.api_key = api_key
        self.default_model = default_model
        self.base_url = "https://openrouter.ai/api/v1"
        self.last_usage: Dict[str, int] = {}

    async def generate(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
        response_format: Optional[Any] = None,
        timeout: Optional[int] = None,
        **kwargs,
    ) -> Any:
        if not self.api_key:
            raise AuthenticationError("OpenRouter API key is not configured", status_code=401, provider="OpenRouter")
        active_model = model or self.default_model
        result, usage = await invoke_openai_compatible(
            provider_name="OpenRouter",
            base_url=self.base_url,
            api_key=self.api_key,
            model=active_model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            timeout=timeout,
            default_headers={
                "HTTP-Referer": "http://localhost:3000",
                "X-Title": "Research OS",
            },
            prefer_json_text=True,
        )
        self.last_usage = usage
        return result

    async def health_check(self) -> bool:
        if not self.api_key:
            return False
        try:
            await self.generate([{"role": "user", "content": "Hi"}], max_tokens=32, timeout=10)
            return True
        except Exception:
            return False
