import os
import time
import logging
import asyncio
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel

from providers.base import LLMProvider
from providers.errors import ProviderError

logger = logging.getLogger(__name__)

class TaskProfile(BaseModel):
    name: str
    primary_provider: str
    fallback_providers: List[str] = []
    timeout: int = 60
    temperature: float = 0.0
    max_tokens: Optional[int] = None

# Circuit breaker state per provider
class ProviderCircuitBreaker:
    """Track provider health and implement circuit breaker pattern."""
    def __init__(self, failure_threshold: int = 3, recovery_timeout: int = 60):
        self.failure_count = 0
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.last_failure_time = 0.0
        self.is_open = False
    
    def record_success(self):
        self.failure_count = 0
        self.is_open = False
    
    def record_failure(self):
        self.failure_count += 1
        self.last_failure_time = time.time()
        if self.failure_count >= self.failure_threshold:
            self.is_open = True
            logger.warning(f"Circuit breaker OPEN for provider (failures: {self.failure_count})")
    
    def can_attempt(self) -> bool:
        if not self.is_open:
            return True
        # Check if recovery timeout has passed
        if time.time() - self.last_failure_time > self.recovery_timeout:
            logger.info(f"Circuit breaker HALF-OPEN for provider (attempting recovery)")
            return True
        return False
    
    def reset(self):
        self.failure_count = 0
        self.is_open = False
        self.last_failure_time = 0.0

PROFILES = {
    "PLANNER": TaskProfile(
        name="PLANNER",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=300,
    ),
    "REASONING": TaskProfile(
        name="REASONING",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=300,
    ),
    "RESEARCH_SYNTHESIS": TaskProfile(
        name="RESEARCH_SYNTHESIS",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=600,
    ),
    "CONTRADICTION_ANALYSIS": TaskProfile(
        name="CONTRADICTION_ANALYSIS",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=300,
    ),
    "RESEARCH_GAP_ANALYSIS": TaskProfile(
        name="RESEARCH_GAP_ANALYSIS",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=300,
    ),
    "FAST_EXTRACTION": TaskProfile(
        name="FAST_EXTRACTION",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=300,
    ),
    "CLAIM_EXTRACTION": TaskProfile(
        name="CLAIM_EXTRACTION",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=600,
    ),
    "CLASSIFICATION": TaskProfile(
        name="CLASSIFICATION",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=180,
    ),
    "FACT_CHECKING": TaskProfile(
        name="FACT_CHECKING",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=300,
    ),
    "SUMMARIZATION": TaskProfile(
        name="SUMMARIZATION",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=300,
    ),
    "WRITER": TaskProfile(
        name="WRITER",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq"],
        timeout=600,
        max_tokens=4000,
    ),
    "WRITER_FACTUAL": TaskProfile(
        name="WRITER_FACTUAL",
        primary_provider="groq",
        fallback_providers=["nvidia", "nvidia_super"],
        timeout=600,
        max_tokens=2000,
        temperature=0.0,
    ),
}

class ModelRouter:
    def __init__(self):
        self.providers: Dict[str, LLMProvider] = {}
        # Groq rate limiting: track last request time and request count
        self._groq_last_request_time: float = 0.0
        self._groq_request_count: int = 0
        self._groq_min_delay: float = 3.0  # Minimum 3 seconds between Groq requests
        self._groq_max_requests_per_minute: int = 15  # Conservative limit
        
        # Circuit breakers per provider
        self._circuit_breakers: Dict[str, ProviderCircuitBreaker] = {}
        
        # Provider health tracking for affinity routing
        self._provider_health: Dict[str, Dict[str, Any]] = {}

    def register_provider(self, name: str, provider: LLMProvider):
        self.providers[name.lower()] = provider
        # Initialize circuit breaker for each provider
        self._circuit_breakers[name.lower()] = ProviderCircuitBreaker(failure_threshold=3, recovery_timeout=60)
        self._provider_health[name.lower()] = {
            "consecutive_failures": 0,
            "total_requests": 0,
            "total_failures": 0,
            "last_success_time": 0.0,
            "last_failure_time": 0.0,
        }

    def _get_circuit_breaker(self, provider_name: str) -> ProviderCircuitBreaker:
        name = provider_name.lower()
        if name not in self._circuit_breakers:
            self._circuit_breakers[name] = ProviderCircuitBreaker()
        return self._circuit_breakers[name]

    def _record_provider_success(self, provider_name: str):
        name = provider_name.lower()
        cb = self._get_circuit_breaker(name)
        cb.record_success()
        health = self._provider_health.get(name, {})
        health["consecutive_failures"] = 0
        health["total_requests"] = health.get("total_requests", 0) + 1
        health["last_success_time"] = time.time()

    def _record_provider_failure(self, provider_name: str):
        name = provider_name.lower()
        cb = self._get_circuit_breaker(name)
        cb.record_failure()
        health = self._provider_health.get(name, {})
        health["consecutive_failures"] = health.get("consecutive_failures", 0) + 1
        health["total_requests"] = health.get("total_requests", 0) + 1
        health["total_failures"] = health.get("total_failures", 0) + 1
        health["last_failure_time"] = time.time()

    def _should_skip_provider(self, provider_name: str) -> bool:
        """Check if provider should be skipped due to circuit breaker or health."""
        cb = self._get_circuit_breaker(provider_name)
        return not cb.can_attempt()

    async def _apply_groq_rate_limit(self):
        """Apply rate limiting for Groq provider to avoid exhaustion."""
        if self._groq_request_count > 0:
            elapsed = time.time() - self._groq_last_request_time
            if elapsed < self._groq_min_delay:
                wait_time = self._groq_min_delay - elapsed
                logger.info(f"[GROQ_RATE_LIMIT] Waiting {wait_time:.1f}s before next Groq request")
                await asyncio.sleep(wait_time)
        
        self._groq_last_request_time = time.time()
        self._groq_request_count += 1
        
        # Reset counter after 60 seconds
        if self._groq_request_count >= self._groq_max_requests_per_minute:
            logger.info("[GROQ_RATE_LIMIT] Approaching rate limit, adding extra delay")
            await asyncio.sleep(5.0)
            self._groq_request_count = 0

    def _emit_fallback(self, task: str, primary: str, fallback: str, reason: str):
        event = {
            "type": "model_fallback",
            "task": task,
            "primary_provider": primary,
            "fallback_provider": fallback,
            "reason": reason,
            "timestamp": time.time()
        }
        logger.warning(f"MODEL_FALLBACK: {event}")
        print(f"[TELEMETRY] MODEL_FALLBACK: {event}")

    def _parse_retry_after(self, error: Exception) -> Optional[float]:
        """Extract Retry-After seconds from error message if present."""
        error_str = str(error)
        # Pattern: "retry after 30 seconds" or "Retry-After: 30"
        retry_match = re.search(r'(?:retry.after|Retry.After)[\s:=]+(\d+)', error_str, re.IGNORECASE)
        if retry_match:
            return float(retry_match.group(1))
        # Pattern: "429 ... retry in 30s"
        retry_match2 = re.search(r'retry.in.(\d+)', error_str, re.IGNORECASE)
        if retry_match2:
            return float(retry_match2.group(1))
        # Pattern: HTTP header style "retry-after: 30"
        retry_match3 = re.search(r'retry.after[:\s]+(\d+)', error_str, re.IGNORECASE)
        if retry_match3:
            return float(retry_match3.group(1))
        return None

    def _log_provider_failure(self, provider_name: str, task: str, attempt: int, error: Exception, latency_ms: int):
        """Log structured provider failure for observability."""
        error_str = str(error)
        is_rate_limit = "429" in error_str.lower() or "rate limit" in error_str.lower()
        is_unavailable = "503" in error_str.lower() or "service unavailable" in error_str.lower() or "overloaded" in error_str.lower()
        is_timeout = "timeout" in error_str.lower()
        
        event = {
            "type": "provider_failure",
            "provider": provider_name,
            "task": task,
            "attempt": attempt,
            "latency_ms": latency_ms,
            "error_type": type(error).__name__,
            "error_message": error_str[:200],
            "is_rate_limit": is_rate_limit,
            "is_unavailable": is_unavailable,
            "is_timeout": is_timeout,
            "timestamp": time.time()
        }
        logger.warning(f"PROVIDER_FAILURE: {event}")
        print(f"[TELEMETRY] PROVIDER_FAILURE: {event}")

    def _log_provider_success(self, provider_name: str, task: str, attempt: int, latency_ms: int):
        """Log structured provider success for observability."""
        event = {
            "type": "provider_success",
            "provider": provider_name,
            "task": task,
            "attempt": attempt,
            "latency_ms": latency_ms,
            "timestamp": time.time()
        }
        logger.info(f"PROVIDER_SUCCESS: {event}")
        print(f"[TELEMETRY] PROVIDER_SUCCESS: {event}")

    async def generate(
        self,
        task: str,
        messages: List[Dict[str, Any]],
        response_format: Optional[Any] = None,
        temperature: Optional[float] = None,
        max_retries: int = 2,
        **kwargs
    ) -> Any:
        profile = PROFILES.get(task)
        if not profile:
            profile = PROFILES["REASONING"]
        
        # For WRITER tasks, apply provider affinity: prefer Groq if NVIDIA has recent failures
        providers_to_try = [profile.primary_provider] + profile.fallback_providers
        providers_to_try = [p for p in providers_to_try if p and p in self.providers]
        
        # Provider affinity: if task is WRITER/WRITER_FACTUAL and Groq is available, 
        # check if NVIDIA has high failure rate and prefer Groq
        if task in ("WRITER", "WRITER_FACTUAL"):
            nvidia_health = self._provider_health.get("nvidia", {})
            groq_health = self._provider_health.get("groq", {})
            nvidia_failures = nvidia_health.get("consecutive_failures", 0)
            groq_failures = groq_health.get("consecutive_failures", 0)
            
            # If NVIDIA has more consecutive failures than Groq, prefer Groq
            if nvidia_failures > groq_failures and "groq" in providers_to_try:
                # Move Groq to front
                providers_to_try = [p for p in providers_to_try if p != "groq"]
                providers_to_try = ["groq"] + providers_to_try
                logger.info(f"[AFFINITY] WRITER task: preferring Groq due to NVIDIA failures (nvidia={nvidia_failures}, groq={groq_failures})")
        
        # Filter out providers with open circuit breakers
        providers_to_try = [p for p in providers_to_try if not self._should_skip_provider(p)]
        
        logger.info(f"[TELEMETRY] providers_to_try for {task}: {providers_to_try}")
        
        temp = temperature if temperature is not None else profile.temperature
        
        last_error = None
        
        for provider_name in providers_to_try:
            provider = self.providers.get(provider_name)
            if not provider:
                continue
                
            # Apply rate limiting for Groq provider
            if provider_name.lower() == "groq":
                await self._apply_groq_rate_limit()
            
            # Try each provider - fail fast on rate limits/unavailable to next provider
            for attempt in range(2):
                try:
                    start_time = time.time()
                    result = await provider.generate(
                        messages=messages,
                        temperature=temp if temperature is not None else 0.0,
                        max_tokens=profile.max_tokens,
                        response_format=response_format,
                        timeout=profile.timeout,
                    )
                    latency = int((time.time() - start_time) * 1000)
                    self._log_provider_success(provider_name, task, attempt, latency)
                    self._record_provider_success(provider_name)
                    return result
                except Exception as e:
                    last_error = e
                    latency = int((time.time() - start_time) * 1000)
                    self._log_provider_failure(provider_name, task, attempt, e, latency)
                    self._record_provider_failure(provider_name)
                    
                    # Check for rate limit or service unavailable
                    error_str = str(e).lower()
                    is_rate_limit = "429" in error_str or "rate limit" in error_str
                    is_unavailable = "503" in error_str or "service unavailable" in error_str or "overloaded" in error_str
                    is_timeout = "timeout" in error_str
                    
                    # Extract Retry-After if present
                    retry_after = self._parse_retry_after(e)
                    
                    # FAIL FAST: On rate limit (429) or service unavailable (503), immediately try next provider
                    # Don't retry the same provider - it will just fail again
                    if is_rate_limit or is_unavailable:
                        # Respect Retry-After header if present
                        if retry_after and retry_after > 0:
                            wait_time = min(retry_after, 30)  # Cap at 30 seconds
                            logger.info(f"Provider {provider_name} returned {('429' if is_rate_limit else '503')}, Retry-After: {retry_after}s, waiting {wait_time}s before fallback")
                            await asyncio.sleep(wait_time)
                        else:
                            logger.info(f"Provider {provider_name} returned {('429' if is_rate_limit else '503')}, failing fast to next provider")
                        break
                    
                    # For other errors (timeout, etc.), retry once with short wait
                    if attempt < 1:
                        if is_timeout:
                            wait_time = 2
                        else:
                            wait_time = 2
                        logger.info(f"Waiting {wait_time}s before retry... (timeout={is_timeout})")
                        await asyncio.sleep(wait_time)
                    else:
                        # Last attempt for this provider failed, break to next provider
                        logger.info(f"Provider {provider_name} failed after retries, trying next provider")
                        break
        
        raise ProviderError(f"All providers failed for task {task}. Last error: {last_error}")

model_router = ModelRouter()
