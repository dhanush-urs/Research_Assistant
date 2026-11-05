"""
Model plugin interface for Research OS.

Model plugins provide LLM inference capabilities from various
providers like OpenAI, Anthropic, Gemini, OpenRouter, etc.
"""

from abc import abstractmethod
from typing import Dict, Any, Optional, List
from pydantic import BaseModel, Field
from datetime import datetime

from .plugin import Plugin, PluginConfig


class ModelMessage(BaseModel):
    """Message for model inference"""
    role: str  # system, user, assistant
    content: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ModelInput(BaseModel):
    """Input for model inference"""
    model: str
    messages: List[ModelMessage]
    temperature: float = 0.7
    max_tokens: int = 1000
    top_p: float = 1.0
    frequency_penalty: float = 0.0
    presence_penalty: float = 0.0
    stop: Optional[List[str]] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ModelOutput(BaseModel):
    """Output from model inference"""
    content: str
    finish_reason: str
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    model: str
    provider: str
    latency_seconds: float = 0.0
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ModelCapability(BaseModel):
    """Capability description for a model"""
    model_id: str
    provider: str
    context_window: int
    max_output_tokens: int
    supports_streaming: bool
    supports_function_calling: bool
    supports_vision: bool
    cost_per_1k_input_tokens: float
    cost_per_1k_output_tokens: float


class ModelPlugin(Plugin):
    """
    Base interface for model provider plugins.
    
    Model plugins provide LLM inference capabilities from various
    providers. They handle authentication, rate limiting, and cost tracking.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._models: Dict[str, ModelCapability] = {}
        self._total_tokens_used: int = 0
        self._total_cost_usd: float = 0.0
    
    @property
    def plugin_type(self) -> str:
        return "model"
    
    @abstractmethod
    async def infer(self, input_data: ModelInput) -> ModelOutput:
        """
        Perform model inference.
        
        Args:
            input_data: Model input with messages and parameters
            
        Returns:
            ModelOutput with generated content and metadata
        """
        pass
    
    @abstractmethod
    async def infer_stream(self, input_data: ModelInput):
        """
        Perform streaming model inference.
        
        Args:
            input_data: Model input with messages and parameters
            
        Yields:
            Chunks of generated content
        """
        pass
    
    @abstractmethod
    async def register_models(self) -> Dict[str, ModelCapability]:
        """
        Register available models.
        
        Returns:
            Dict mapping model IDs to model capabilities
        """
        pass
    
    @abstractmethod
    async def validate_api_key(self) -> bool:
        """
        Validate the API key is working.
        
        Returns:
            True if API key is valid, False otherwise
        """
        pass
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return model capabilities"""
        if not self._models:
            self._models = await self.register_models()
        return {
            model_id: cap.model_dump() 
            for model_id, cap in self._models.items()
        }
    
    def has_model(self, model_id: str) -> bool:
        """Check if provider supports a model"""
        return model_id in self._models
    
    def get_model_capability(self, model_id: str) -> Optional[ModelCapability]:
        """Get capability description for a model"""
        return self._models.get(model_id)
    
    def _track_usage(self, tokens: int, cost: float) -> None:
        """Track token usage and cost"""
        self._total_tokens_used += tokens
        self._total_cost_usd += cost
    
    def get_usage_stats(self) -> Dict[str, Any]:
        """Get usage statistics"""
        return {
            "total_tokens_used": self._total_tokens_used,
            "total_cost_usd": self._total_cost_usd,
            "models_available": len(self._models)
        }
