import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from providers.base import LLMProvider
from providers.errors import (
    AuthenticationError,
    ModelUnavailableError,
    ProviderError,
    RateLimitError,
)
from utils.security import redact_secrets

logger = logging.getLogger(__name__)


class TaskProfile(BaseModel):
    name: str
    primary_provider: str
    fallback_providers: List[str] = []
    timeout: int = 60
    temperature: float = 0.0
    max_tokens: Optional[int] = None


class ProviderCircuitBreaker:
    """Track provider health and implement circuit breaker + cooldown pattern."""

    def __init__(self, failure_threshold: int = 3, recovery_timeout: int = 60):
        self.failure_count = 0
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.last_failure_time = 0.0
        self.cooldown_until = 0.0
        self.is_open = False
        self.permanent_error = False

    def record_success(self):
        self.failure_count = 0
        self.is_open = False
        self.permanent_error = False
        self.cooldown_until = 0.0

    def record_cooldown(self, seconds: float):
        """Temporarily skip provider (e.g., after 429 Retry-After) without waiting inline."""
        capped = max(1.0, min(seconds, 120.0))
        self.cooldown_until = max(self.cooldown_until, time.time() + capped)

    def record_failure(self, *, permanent: bool = False, cooldown_seconds: Optional[float] = None):
        self.failure_count += 1
        self.last_failure_time = time.time()
        if permanent:
            self.is_open = True
            self.permanent_error = True
            self.cooldown_until = time.time() + (cooldown_seconds or 300.0)
            logger.warning(f"Circuit breaker OPEN (auth/model unavailable, cooldown {cooldown_seconds or 300.0:.0f}s)")
            return
        if cooldown_seconds is not None and cooldown_seconds > 0:
            self.record_cooldown(cooldown_seconds)
        if self.failure_count >= self.failure_threshold:
            self.is_open = True
            self.cooldown_until = max(self.cooldown_until, time.time() + self.recovery_timeout)
            logger.warning(f"Circuit breaker OPEN for provider (failures: {self.failure_count})")

    def can_attempt(self) -> bool:
        now = time.time()
        if now < self.cooldown_until:
            return False
        if not self.is_open:
            return True
        if now - self.last_failure_time >= self.recovery_timeout:
            logger.info("Circuit breaker HALF-OPEN (attempting recovery)")
            return True
        return False

    def state_label(self) -> str:
        now = time.time()
        if self.is_open:
            if now >= max(self.cooldown_until, self.last_failure_time + self.recovery_timeout):
                return "half_open"
            return "open"
        if now < self.cooldown_until:
            return "cooldown"
        return "closed"

    def reset(self):
        self.failure_count = 0
        self.is_open = False
        self.permanent_error = False
        self.last_failure_time = 0.0
        self.cooldown_until = 0.0


# Canonical task profiles aligned with verified free-tier models:
# - Reasoning/planning/verification/analysis/writing:
#     nvidia (Nemotron 3.5 Super VL 120B) -> nvidia_super (Nemotron 3 Nano Omni 30B Reasoning)
#     -> groq (openai/gpt-oss-120b) -> gemini (gemini-3.5-flash-lite) -> openrouter (free reasoning)
# - Document processing, classification & extraction:
#     gemini (gemini-3.5-flash-lite) -> groq_fast (openai/gpt-oss-20b)
#     -> nvidia_super -> groq -> nvidia -> openrouter
# - Lightweight high-speed tasks:
#     groq_fast (openai/gpt-oss-20b) -> gemini -> nvidia_super -> openrouter
PROFILES: Dict[str, TaskProfile] = {
    "PLANNER": TaskProfile(
        name="PLANNER",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq", "gemini", "openrouter"],
        timeout=120,
        max_tokens=4096,
    ),
    "REASONING": TaskProfile(
        name="REASONING",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq", "gemini", "openrouter"],
        timeout=120,
        max_tokens=4096,
    ),
    "RESEARCH_SYNTHESIS": TaskProfile(
        name="RESEARCH_SYNTHESIS",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq", "gemini", "openrouter"],
        timeout=180,
        max_tokens=6000,
    ),
    "CONTRADICTION_ANALYSIS": TaskProfile(
        name="CONTRADICTION_ANALYSIS",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq", "gemini", "openrouter"],
        timeout=120,
        max_tokens=4096,
    ),
    "RESEARCH_GAP_ANALYSIS": TaskProfile(
        name="RESEARCH_GAP_ANALYSIS",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq", "gemini", "openrouter"],
        timeout=120,
        max_tokens=4096,
    ),
    "FAST_EXTRACTION": TaskProfile(
        name="FAST_EXTRACTION",
        primary_provider="gemini",
        fallback_providers=["groq_fast", "nvidia_super", "groq", "openrouter"],
        timeout=90,
        max_tokens=3072,
    ),
    "CLAIM_EXTRACTION": TaskProfile(
        name="CLAIM_EXTRACTION",
        primary_provider="gemini",
        fallback_providers=["groq_fast", "nvidia_super", "groq", "nvidia", "openrouter"],
        timeout=120,
        max_tokens=6000,
    ),
    "CLASSIFICATION": TaskProfile(
        name="CLASSIFICATION",
        primary_provider="gemini",
        fallback_providers=["groq_fast", "nvidia_super", "openrouter"],
        timeout=60,
        max_tokens=512,
    ),
    "FACT_CHECKING": TaskProfile(
        name="FACT_CHECKING",
        primary_provider="gemini",
        fallback_providers=["groq_fast", "nvidia_super", "groq", "nvidia", "openrouter"],
        timeout=90,
        max_tokens=512,
    ),
    "SUMMARIZATION": TaskProfile(
        name="SUMMARIZATION",
        primary_provider="gemini",
        fallback_providers=["groq_fast", "groq", "nvidia", "openrouter"],
        timeout=120,
        max_tokens=1536,
    ),
    "LIGHTWEIGHT": TaskProfile(
        name="LIGHTWEIGHT",
        primary_provider="groq_fast",
        fallback_providers=["gemini", "nvidia_super", "openrouter"],
        timeout=60,
        max_tokens=512,
    ),
    "WRITER": TaskProfile(
        name="WRITER",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq", "gemini", "openrouter"],
        timeout=180,
        max_tokens=8000,
    ),
    "WRITER_FACTUAL": TaskProfile(
        name="WRITER_FACTUAL",
        primary_provider="nvidia",
        fallback_providers=["nvidia_super", "groq", "gemini", "openrouter"],
        timeout=180,
        max_tokens=6000,
        temperature=0.0,
    ),
}


class ModelRouter:
    def __init__(self):
        self.providers: Dict[str, LLMProvider] = {}
        # Provider-specific sliding-window rate-limit tracking (no cross-model pollution)
        self._provider_windows: Dict[str, Dict[str, float]] = {}
        self._provider_quotas: Dict[str, Dict[str, float]] = self._load_default_quotas()

        self._circuit_breakers: Dict[str, ProviderCircuitBreaker] = {}
        self._provider_health: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _load_default_quotas() -> Dict[str, Dict[str, float]]:
        try:
            from config import settings
            return {
                "groq": {
                    "rpm": float(settings.groq_rpm_limit),
                    "tpm": float(settings.groq_tpm_limit),
                    "min_delay": float(settings.groq_min_delay_seconds),
                },
                "groq_fast": {
                    "rpm": float(settings.groq_fast_rpm_limit),
                    "tpm": float(settings.groq_tpm_limit),
                    "min_delay": float(settings.groq_fast_min_delay_seconds),
                },
                "gemini": {
                    "rpm": float(settings.gemini_rpm_limit),
                    "tpm": 250000.0,
                    "min_delay": float(settings.gemini_min_delay_seconds),
                },
            }
        except Exception:
            return {
                "groq": {"rpm": 20.0, "tpm": 7500.0, "min_delay": 3.0},
                "groq_fast": {"rpm": 10.0, "tpm": 7500.0, "min_delay": 6.0},
                "gemini": {"rpm": 12.0, "tpm": 250000.0, "min_delay": 1.5},
            }

    def _get_window(self, provider_name: str) -> Dict[str, float]:
        key = provider_name.lower()
        if key not in self._provider_windows:
            base_delay = self._provider_quotas.get(key, {}).get("min_delay", 0.0)
            self._provider_windows[key] = {
                "window_start": time.time(),
                "last_request": 0.0,
                "requests": 0.0,
                "tokens": 0.0,
                "adaptive_delay": float(base_delay),
            }
        return self._provider_windows[key]

    def register_provider(self, name: str, provider: LLMProvider):
        key = name.lower()
        self.providers[key] = provider
        self._circuit_breakers[key] = ProviderCircuitBreaker(failure_threshold=3, recovery_timeout=60)
        self._provider_health[key] = {
            "provider_class": type(provider).__name__,
            "model": getattr(provider, "default_model", getattr(provider, "model", "unknown")),
            "consecutive_failures": 0,
            "total_requests": 0,
            "total_successes": 0,
            "total_failures": 0,
            "rate_limit_hits": 0,
            "timeout_hits": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "total_latency_ms": 0,
            "last_success_time": 0.0,
            "last_failure_time": 0.0,
            "last_error": None,
        }

    def reset_circuit_breakers(self):
        for cb in self._circuit_breakers.values():
            cb.reset()

    def _get_circuit_breaker(self, provider_name: str) -> ProviderCircuitBreaker:
        name = provider_name.lower()
        if name not in self._circuit_breakers:
            self._circuit_breakers[name] = ProviderCircuitBreaker()
        return self._circuit_breakers[name]

    def _record_provider_success(self, provider_name: str, latency_ms: int = 0, usage: Optional[Dict[str, int]] = None):
        name = provider_name.lower()
        self._get_circuit_breaker(name).record_success()
        health = self._provider_health.setdefault(name, {})
        health["consecutive_failures"] = 0
        health["total_requests"] = health.get("total_requests", 0) + 1
        health["total_successes"] = health.get("total_successes", 0) + 1
        health["total_latency_ms"] = health.get("total_latency_ms", 0) + latency_ms
        health["last_success_time"] = time.time()
        health["last_error"] = None
        if usage:
            pt = int(usage.get("prompt_tokens", 0))
            ct = int(usage.get("completion_tokens", 0))
            tt = int(usage.get("total_tokens", pt + ct))
            health["prompt_tokens"] = health.get("prompt_tokens", 0) + pt
            health["completion_tokens"] = health.get("completion_tokens", 0) + ct
            health["total_tokens"] = health.get("total_tokens", 0) + tt
            if name in self._provider_quotas:
                win = self._get_window(name)
                win["tokens"] += tt
                # Smoothly decay adaptive delay back toward baseline after clean successes
                base_delay = self._provider_quotas[name]["min_delay"]
                win["adaptive_delay"] = max(base_delay, win.get("adaptive_delay", base_delay) * 0.9)

    def _record_provider_failure(
        self,
        provider_name: str,
        error: Exception,
        *,
        is_rate_limit: bool = False,
        is_timeout: bool = False,
        is_permanent: bool = False,
        cooldown_seconds: Optional[float] = None,
    ):
        name = provider_name.lower()
        self._get_circuit_breaker(name).record_failure(
            permanent=is_permanent,
            cooldown_seconds=cooldown_seconds,
        )
        health = self._provider_health.setdefault(name, {})
        health["consecutive_failures"] = health.get("consecutive_failures", 0) + 1
        health["total_requests"] = health.get("total_requests", 0) + 1
        health["total_failures"] = health.get("total_failures", 0) + 1
        if is_rate_limit:
            health["rate_limit_hits"] = health.get("rate_limit_hits", 0) + 1
            if name in self._provider_quotas:
                win = self._get_window(name)
                base_delay = self._provider_quotas[name]["min_delay"]
                cur = max(base_delay, win.get("adaptive_delay", base_delay))
                win["adaptive_delay"] = min(12.0, cur * 1.5)
        if is_timeout:
            health["timeout_hits"] = health.get("timeout_hits", 0) + 1
        health["last_failure_time"] = time.time()
        health["last_error"] = redact_secrets(str(error))[:240]

    def _should_skip_provider(self, provider_name: str) -> bool:
        return not self._get_circuit_breaker(provider_name).can_attempt()

    async def _apply_provider_rate_limit(self, provider_name: str) -> bool:
        """
        Enforce provider-specific RPM/TPM sliding-window pacing.
        Returns True if the provider is within quota (or after brief wait),
        or False if it should be skipped right now so a fallback can run immediately.
        """
        key = provider_name.lower()
        quota = self._provider_quotas.get(key)
        if not quota:
            return True

        win = self._get_window(key)
        now = time.time()
        if now - win["window_start"] >= 60.0:
            win["window_start"] = now
            win["requests"] = 0.0
            win["tokens"] = 0.0

        # If RPM or TPM window is exhausted, set short cooldown and fail fast to fallback
        if win["requests"] >= quota["rpm"] or win["tokens"] >= quota["tpm"]:
            remaining = max(1.0, 60.0 - (now - win["window_start"]))
            logger.info(
                f"[RATE_LIMIT] {key} hit configured quota "
                f"({int(win['requests'])}/{int(quota['rpm'])} RPM, "
                f"{int(win['tokens'])}/{int(quota['tpm'])} TPM); cooling down {remaining:.1f}s"
            )
            self._get_circuit_breaker(key).record_cooldown(remaining)
            return False

        effective_delay = max(quota["min_delay"], win.get("adaptive_delay", quota["min_delay"]))
        if win["requests"] > 0 and effective_delay > 0:
            elapsed = now - win["last_request"]
            if elapsed < effective_delay:
                wait_time = effective_delay - elapsed
                if wait_time <= 6.0:
                    logger.debug(f"[RATE_LIMIT] {key} adaptive pacing wait {wait_time:.2f}s")
                    await asyncio.sleep(wait_time)
                else:
                    self._get_circuit_breaker(key).record_cooldown(wait_time)
                    return False

        win["last_request"] = time.time()
        win["requests"] += 1.0
        return True

    async def _apply_groq_rate_limit(self):
        """Backwards-compatible helper delegating to provider-specific pacing."""
        await self._apply_provider_rate_limit("groq")

    def _emit_fallback(self, task: str, primary: str, fallback: str, reason: str):
        logger.warning(
            f"MODEL_FALLBACK task={task} from={primary} to={fallback} reason={redact_secrets(reason)[:160]}"
        )

    def _parse_retry_after(self, error: Exception) -> Optional[float]:
        """Extract Retry-After seconds from typed error attribute or error message."""
        attr = getattr(error, "retry_after", None)
        if isinstance(attr, (int, float)) and attr > 0:
            return float(attr)
        error_str = str(error)
        for pattern in (
            r"(?:retry[.\s_-]*after)[\s:=]+(\d+(?:\.\d+)?)",
            r"retry[\s._-]+in[\s._-]+(\d+(?:\.\d+)?)",
            r"try again in[\s]+(\d+(?:\.\d+)?)",
        ):
            match = re.search(pattern, error_str, re.IGNORECASE)
            if match:
                return float(match.group(1))
        return None

    def _log_provider_failure(self, provider_name: str, task: str, attempt: int, error: Exception, latency_ms: int):
        error_str = redact_secrets(str(error))
        lower = error_str.lower()
        logger.warning(
            f"PROVIDER_FAILURE provider={provider_name} task={task} attempt={attempt} "
            f"latency_ms={latency_ms} type={type(error).__name__} "
            f"rate_limit={'429' in lower or 'rate limit' in lower} "
            f"unavailable={'503' in lower or 'service unavailable' in lower} "
            f"msg={error_str[:200]}"
        )

    def _log_provider_success(self, provider_name: str, task: str, attempt: int, latency_ms: int):
        logger.info(
            f"PROVIDER_SUCCESS provider={provider_name} task={task} attempt={attempt} latency_ms={latency_ms}"
        )

    def get_health_snapshot(self) -> Dict[str, Any]:
        """Return sanitized provider health, circuit-breaker status, and token usage."""
        snapshot: Dict[str, Any] = {}
        now = time.time()
        for name, health in self._provider_health.items():
            cb = self._get_circuit_breaker(name)
            total_ok = health.get("total_successes", 0)
            avg_latency = (health.get("total_latency_ms", 0) / total_ok) if total_ok else 0.0
            snapshot[name] = {
                "model": health.get("model", "unknown"),
                "circuit_state": cb.state_label(),
                "cooldown_remaining_s": round(max(0.0, cb.cooldown_until - now), 1),
                "total_requests": health.get("total_requests", 0),
                "total_successes": total_ok,
                "total_failures": health.get("total_failures", 0),
                "rate_limit_hits": health.get("rate_limit_hits", 0),
                "timeout_hits": health.get("timeout_hits", 0),
                "prompt_tokens": health.get("prompt_tokens", 0),
                "completion_tokens": health.get("completion_tokens", 0),
                "total_tokens": health.get("total_tokens", 0),
                "avg_latency_ms": round(avg_latency, 1),
                "last_error": health.get("last_error"),
            }
        return snapshot

    async def generate(
        self,
        task: str,
        messages: List[Dict[str, Any]],
        response_format: Optional[Any] = None,
        temperature: Optional[float] = None,
        max_retries: int = 2,
        **kwargs,
    ) -> Any:
        profile = PROFILES.get(task) or PROFILES["REASONING"]

        registered_chain = [profile.primary_provider] + list(profile.fallback_providers)
        # Deduplicate while preserving priority order
        seen = set()
        chain = []
        for p in registered_chain:
            if p and p in self.providers and p not in seen:
                seen.add(p)
                chain.append(p)

        if not chain:
            raise ProviderError(f"No providers registered for task {task}")

        # Filter out providers with open circuit breakers or active cooldowns
        providers_to_try = [p for p in chain if not self._should_skip_provider(p)]

        # If all providers are in cooldown (NOT permanent auth/404 failure), briefly allow the soonest one
        if not providers_to_try:
            transient = [
                p for p in chain if not self._get_circuit_breaker(p).permanent_error
            ]
            if transient:
                soonest = min(transient, key=lambda p: self._get_circuit_breaker(p).cooldown_until)
                wait_s = max(0.0, self._get_circuit_breaker(soonest).cooldown_until - time.time())
                if wait_s <= 10.0:
                    if wait_s > 0:
                        logger.info(f"[MODEL_ROUTER] All providers cooling down; waiting {wait_s:.1f}s for {soonest}")
                        await asyncio.sleep(wait_s)
                    providers_to_try = [soonest]

        if not providers_to_try:
            statuses = {p: self._get_circuit_breaker(p).state_label() for p in chain}
            raise ProviderError(f"All providers unavailable for task {task}. Circuit states: {statuses}")

        logger.info(f"[TELEMETRY] providers_to_try for {task}: {providers_to_try}")

        temp = temperature if temperature is not None else profile.temperature
        last_error: Optional[Exception] = None
        last_provider: Optional[str] = None
        max_attempts_per_provider = max(1, min(max_retries, 2))

        for provider_name in providers_to_try:
            provider = self.providers.get(provider_name)
            if not provider:
                continue
            if last_provider is not None and last_error is not None:
                self._emit_fallback(task, last_provider, provider_name, str(last_error))

            if provider_name.lower() in self._provider_quotas:
                allowed = await self._apply_provider_rate_limit(provider_name)
                if not allowed:
                    last_provider = provider_name
                    last_error = RateLimitError(f"{provider_name} paused to respect configured RPM/TPM quota")
                    continue

            for attempt in range(max_attempts_per_provider):
                start_time = time.time()
                try:
                    result = await provider.generate(
                        messages=messages,
                        temperature=temp,
                        max_tokens=kwargs.get("max_tokens", profile.max_tokens),
                        response_format=response_format,
                        timeout=kwargs.get("timeout", profile.timeout),
                    )
                    if response_format is None:
                        raw_content = getattr(result, "content", None)
                        if isinstance(raw_content, str):
                            visible = re.sub(r"<think>.*?</think>", "", raw_content, flags=re.DOTALL | re.IGNORECASE)
                            visible = re.sub(r"<think>.*$", "", visible, flags=re.DOTALL | re.IGNORECASE).strip()
                            if not visible:
                                fr = getattr(result, "finish_reason", None) or "unknown"
                                raise ProviderError(
                                    f"{provider_name} returned empty visible output (finish_reason={fr})",
                                    provider=provider_name,
                                )
                    latency = int((time.time() - start_time) * 1000)
                    usage = getattr(provider, "last_usage", None) or getattr(result, "usage", None)
                    self._log_provider_success(provider_name, task, attempt, latency)
                    self._record_provider_success(provider_name, latency_ms=latency, usage=usage)
                    return result
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    last_error = e
                    last_provider = provider_name
                    latency = int((time.time() - start_time) * 1000)
                    self._log_provider_failure(provider_name, task, attempt, e, latency)

                    error_str = str(e).lower()
                    is_auth_or_missing = isinstance(e, (AuthenticationError, ModelUnavailableError)) or any(
                        tok in error_str for tok in ("401", "403", "404", "410", "end of life", "not found for account")
                    )
                    is_rate_limit = isinstance(e, RateLimitError) or "429" in error_str or "rate limit" in error_str or "quota" in error_str
                    is_unavailable = "503" in error_str or "502" in error_str or "504" in error_str or "service unavailable" in error_str or "overloaded" in error_str
                    is_timeout = "timeout" in error_str or isinstance(e, (TimeoutError, asyncio.TimeoutError))
                    retry_after = self._parse_retry_after(e)

                    if is_auth_or_missing:
                        self._record_provider_failure(
                            provider_name, e, is_permanent=True, cooldown_seconds=300.0
                        )
                        break

                    if is_rate_limit or is_unavailable:
                        cooldown = retry_after if (retry_after and retry_after > 0) else (15.0 if is_rate_limit else 10.0)
                        self._record_provider_failure(
                            provider_name, e, is_rate_limit=is_rate_limit, cooldown_seconds=cooldown
                        )
                        # FAIL FAST to the next provider instead of blocking inline!
                        break

                    self._record_provider_failure(provider_name, e, is_timeout=is_timeout)

                    if attempt < max_attempts_per_provider - 1:
                        wait_time = 2.0
                        logger.info(f"Waiting {wait_time:.1f}s before retrying {provider_name} (timeout={is_timeout})")
                        await asyncio.sleep(wait_time)
                    else:
                        break

        raise ProviderError(
            f"All providers failed for task {task}. Last error: {redact_secrets(str(last_error))[:240]}"
        )


model_router = ModelRouter()
