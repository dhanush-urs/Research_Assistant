from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from pydantic import BaseModel

class LLMProvider(ABC):
    """
    Abstract base class for all LLM providers.
    """

    def __init__(self, provider_name: str):
        self.provider_name = provider_name

    @abstractmethod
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
        """
        Generate a response from the provider.
        
        Args:
            messages: List of message dicts (e.g., [{"role": "user", "content": "..."}]).
            model: The specific model string to use.
            temperature: Sampling temperature.
            max_tokens: Maximum tokens to generate.
            response_format: A Pydantic model class to force structured output.
            timeout: Request timeout in seconds.
            kwargs: Additional provider-specific arguments.
            
        Returns:
            If response_format is provided, returns an instance of that Pydantic class.
            Otherwise, returns a standard object with a `.content` attribute.
        """
        pass

    @abstractmethod
    async def health_check(self) -> bool:
        """
        Verify the provider is reachable and API keys are valid.
        """
        pass

    def get_capabilities(self) -> Dict[str, Any]:
        """
        Return the provider's capabilities.
        """
        return {
            "name": self.provider_name,
        }
