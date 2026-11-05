"""
Model Registry for Research OS.

Manages model provider plugins with model routing, fallback, and cost tracking.
"""

import asyncio
from typing import Dict, List, Optional, Any
from datetime import datetime
import logging

from .plugin_registry import PluginRegistry
from .model_plugin import ModelPlugin, ModelInput, ModelOutput, ModelCapability
from .event_bus import EventBus
from .plugin import PluginStatus

logger = logging.getLogger(__name__)


class ModelRegistry(PluginRegistry):
    """
    Registry for model provider plugins.
    
    Extends the base PluginRegistry with model-specific functionality
    including model routing, fallback, and cost tracking.
    """
    
    def __init__(self, event_bus: EventBus):
        super().__init__(event_bus)
        self.model_capabilities: Dict[str, Dict[str, ModelCapability]] = {}
        self.model_routing: Dict[str, str] = {}  # model_id -> provider_id
        self.usage_stats: Dict[str, Dict[str, Any]] = {}
        self.fallback_models: Dict[str, List[str]] = {}
        self._inference_counter = 0
        
        # Subscribe to model-specific events
        self.event_bus.subscribe("model_inference_started", self._on_inference_started)
        self.event_bus.subscribe("model_inference_completed", self._on_inference_completed)
        self.event_bus.subscribe("model_inference_failed", self._on_inference_failed)
    
    async def register_model_provider(
        self,
        provider: ModelPlugin,
        config: Optional[Any] = None
    ) -> None:
        """
        Register a model provider plugin.
        
        Args:
            provider: ModelPlugin instance
            config: Optional provider configuration
        """
        await self.register(provider, config)
        
        # Register models
        models = await provider.register_models()
        self.model_capabilities[provider.plugin_id] = models
        
        # Update routing table
        for model_id in models.keys():
            self.model_routing[model_id] = provider.plugin_id
        
        # Initialize usage stats
        self.usage_stats[provider.plugin_id] = {
            "total_inferences": 0,
            "total_tokens": 0,
            "total_cost_usd": 0.0,
            "successful_inferences": 0,
            "failed_inferences": 0
        }
        
        logger.info(
            f"Registered model provider: {provider.plugin_id} "
            f"with {len(models)} models"
        )
    
    async def infer(
        self,
        model_id: str,
        input_data: ModelInput,
        inference_id: Optional[str] = None
    ) -> ModelOutput:
        """
        Perform model inference.
        
        Args:
            model_id: ID of model to use
            input_data: Model input with messages and parameters
            inference_id: Optional inference ID for tracking
            
        Returns:
            ModelOutput with generated content
            
        Raises:
            ValueError: If model not found or provider not available
        """
        provider_id = self.model_routing.get(model_id)
        if not provider_id:
            raise ValueError(f"Model {model_id} not found in routing table")
        
        provider = await self.get_plugin(provider_id)
        if not provider:
            raise ValueError(f"Provider {provider_id} not found")
        
        if not isinstance(provider, ModelPlugin):
            raise ValueError(f"Plugin {provider_id} is not a model provider")
        
        # Generate inference ID if not provided
        if inference_id is None:
            inference_id = f"inference_{self._inference_counter}"
            self._inference_counter += 1
        
        # Update stats
        self.usage_stats[provider_id]["total_inferences"] += 1
        
        # Emit start event
        await self.event_bus.emit(
            "model_inference_started",
            {
                "provider_id": provider_id,
                "model_id": model_id,
                "inference_id": inference_id,
                "messages_count": len(input_data.messages)
            },
            source="model_registry"
        )
        
        try:
            # Perform inference
            start_time = datetime.utcnow()
            output = await provider.infer(input_data)
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            # Update stats
            self.usage_stats[provider_id]["successful_inferences"] += 1
            self.usage_stats[provider_id]["total_tokens"] += output.tokens_used
            self.usage_stats[provider_id]["total_cost_usd"] += output.cost_usd
            
            # Emit completion event
            await self.event_bus.emit(
                "model_inference_completed",
                {
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "inference_id": inference_id,
                    "tokens_used": output.tokens_used,
                    "cost_usd": output.cost_usd,
                    "duration_seconds": duration
                },
                source="model_registry"
            )
            
            logger.info(
                f"Inference completed: {model_id} via {provider_id} "
                f"({output.tokens_used} tokens, ${output.cost_usd:.4f})"
            )
            return output
            
        except Exception as e:
            # Update stats
            self.usage_stats[provider_id]["failed_inferences"] += 1
            
            # Try fallback if available
            fallback_models = self.fallback_models.get(model_id, [])
            if fallback_models:
                logger.warning(f"Inference failed for {model_id}, trying fallback")
                for fallback_model_id in fallback_models:
                    try:
                        return await self.infer(fallback_model_id, input_data, inference_id)
                    except Exception as fallback_error:
                        logger.error(f"Fallback {fallback_model_id} also failed: {fallback_error}")
            
            # Emit failure event
            await self.event_bus.emit(
                "model_inference_failed",
                {
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "inference_id": inference_id,
                    "error": str(e)
                },
                source="model_registry"
            )
            
            logger.error(f"Inference failed for {model_id}: {e}")
            raise
    
    async def infer_stream(
        self,
        model_id: str,
        input_data: ModelInput,
        inference_id: Optional[str] = None
    ):
        """
        Perform streaming model inference.
        
        Args:
            model_id: ID of model to use
            input_data: Model input with messages and parameters
            inference_id: Optional inference ID for tracking
            
        Yields:
            Chunks of generated content
        """
        provider_id = self.model_routing.get(model_id)
        if not provider_id:
            raise ValueError(f"Model {model_id} not found in routing table")
        
        provider = await self.get_plugin(provider_id)
        if not provider:
            raise ValueError(f"Provider {provider_id} not found")
        
        if not isinstance(provider, ModelPlugin):
            raise ValueError(f"Plugin {provider_id} is not a model provider")
        
        # Generate inference ID if not provided
        if inference_id is None:
            inference_id = f"stream_inference_{self._inference_counter}"
            self._inference_counter += 1
        
        # Emit start event
        await self.event_bus.emit(
            "model_inference_started",
            {
                "provider_id": provider_id,
                "model_id": model_id,
                "inference_id": inference_id,
                "streaming": True
            },
            source="model_registry"
        )
        
        try:
            # Perform streaming inference
            async for chunk in provider.infer_stream(input_data):
                yield chunk
            
            # Emit completion event
            await self.event_bus.emit(
                "model_inference_completed",
                {
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "inference_id": inference_id,
                    "streaming": True
                },
                source="model_registry"
            )
            
        except Exception as e:
            # Emit failure event
            await self.event_bus.emit(
                "model_inference_failed",
                {
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "inference_id": inference_id,
                    "error": str(e)
                },
                source="model_registry"
            )
            
            logger.error(f"Streaming inference failed for {model_id}: {e}")
            raise
    
    async def get_available_models(
        self,
        provider_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get available models.
        
        Args:
            provider_id: Optional provider ID to filter by
            
        Returns:
            Dict of model capabilities
        """
        if provider_id:
            capabilities = self.model_capabilities.get(provider_id, {})
            return {
                model_id: cap.model_dump()
                for model_id, cap in capabilities.items()
            }
        
        # Return all models
        all_models = {}
        for provider_id, capabilities in self.model_capabilities.items():
            for model_id, cap in capabilities.items():
                all_models[model_id] = {
                    **cap.model_dump(),
                    "provider_id": provider_id
                }
        
        return all_models
    
    async def set_fallback_model(
        self,
        model_id: str,
        fallback_model_id: str
    ) -> None:
        """
        Set a fallback model for a primary model.
        
        Args:
            model_id: Primary model ID
            fallback_model_id: Fallback model ID
        """
        if model_id not in self.fallback_models:
            self.fallback_models[model_id] = []
        
        if fallback_model_id not in self.fallback_models[model_id]:
            self.fallback_models[model_id].append(fallback_model_id)
        
        logger.info(f"Set fallback {fallback_model_id} for model {model_id}")
    
    async def get_provider_stats(self, provider_id: str) -> Dict[str, Any]:
        """
        Get statistics for a provider.
        
        Args:
            provider_id: ID of provider
            
        Returns:
            Provider statistics
        """
        stats = self.usage_stats.get(provider_id, {})
        
        if not stats:
            return {
                "provider_id": provider_id,
                "total_inferences": 0,
                "total_tokens": 0,
                "total_cost_usd": 0.0,
                "successful_inferences": 0,
                "failed_inferences": 0,
                "success_rate": 0.0
            }
        
        total = stats["total_inferences"]
        
        return {
            "provider_id": provider_id,
            "total_inferences": total,
            "total_tokens": stats["total_tokens"],
            "total_cost_usd": stats["total_cost_usd"],
            "successful_inferences": stats["successful_inferences"],
            "failed_inferences": stats["failed_inferences"],
            "success_rate": stats["successful_inferences"] / total if total > 0 else 0.0
        }
    
    async def get_total_usage_stats(self) -> Dict[str, Any]:
        """
        Get total usage statistics across all providers.
        
        Returns:
            Total usage statistics
        """
        total_inferences = 0
        total_tokens = 0
        total_cost = 0.0
        successful = 0
        failed = 0
        
        for stats in self.usage_stats.values():
            total_inferences += stats["total_inferences"]
            total_tokens += stats["total_tokens"]
            total_cost += stats["total_cost_usd"]
            successful += stats["successful_inferences"]
            failed += stats["failed_inferences"]
        
        return {
            "total_inferences": total_inferences,
            "total_tokens": total_tokens,
            "total_cost_usd": total_cost,
            "successful_inferences": successful,
            "failed_inferences": failed,
            "success_rate": successful / total_inferences if total_inferences > 0 else 0.0,
            "providers_count": len(self.usage_stats)
        }
    
    async def validate_provider_api_key(self, provider_id: str) -> bool:
        """
        Validate a provider's API key.
        
        Args:
            provider_id: ID of provider
            
        Returns:
            True if API key is valid, False otherwise
        """
        provider = await self.get_plugin(provider_id)
        if not provider:
            return False
        
        if not isinstance(provider, ModelPlugin):
            return False
        
        return await provider.validate_api_key()
    
    async def _on_inference_started(self, event) -> None:
        """Handle inference started event"""
        logger.debug(f"Inference started: {event.data.get('model_id')}")
    
    async def _on_inference_completed(self, event) -> None:
        """Handle inference completed event"""
        logger.debug(f"Inference completed: {event.data.get('model_id')}")
    
    async def _on_inference_failed(self, event) -> None:
        """Handle inference failed event"""
        logger.error(f"Inference failed: {event.data.get('model_id')} - {event.data.get('error')}")
