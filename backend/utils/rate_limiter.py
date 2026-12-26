import asyncio
import time
from typing import Optional
from collections import deque
import logging

logger = logging.getLogger(__name__)


class TokenBucket:
    """
    Token bucket rate limiter implementation.
    
    Allows bursts up to capacity, then refills at refill_rate tokens per second.
    """
    
    def __init__(self, capacity: int, refill_rate: float):
        """
        Initialize token bucket.
        
        Args:
            capacity: Maximum number of tokens (burst capacity)
            refill_rate: Tokens added per second (sustained rate)
        """
        self.capacity = capacity
        self.refill_rate = refill_rate
        self.tokens = capacity
        self.last_refill = time.time()
        self._lock = asyncio.Lock()
    
    async def acquire(self, tokens: int = 1, timeout: Optional[float] = None) -> bool:
        """
        Acquire tokens from the bucket.
        
        Args:
            tokens: Number of tokens to acquire
            timeout: Maximum time to wait for tokens (None = wait indefinitely)
            
        Returns:
            True if tokens were acquired, False if timeout occurred
        """
        async with self._lock:
            self._refill()
            
            if self.tokens >= tokens:
                self.tokens -= tokens
                return True
            
            # Not enough tokens, wait for refill
            if timeout is not None and timeout <= 0:
                return False
            
            # Calculate wait time needed
            tokens_needed = tokens - self.tokens
            wait_time = tokens_needed / self.refill_rate
            
            if timeout is not None and wait_time > timeout:
                return False
            
            # Wait for refill
            await asyncio.sleep(wait_time)
            self._refill()
            
            if self.tokens >= tokens:
                self.tokens -= tokens
                return True
            
            return False
    
    def _refill(self):
        """Refill tokens based on elapsed time."""
        now = time.time()
        elapsed = now - self.last_refill
        if elapsed > 0:
            new_tokens = elapsed * self.refill_rate
            self.tokens = min(self.capacity, self.tokens + new_tokens)
            self.last_refill = now
    
    async def available_tokens(self) -> int:
        """Get current available tokens."""
        async with self._lock:
            self._refill()
            return int(self.tokens)


# Pre-configured rate limiters for different API types
# Conservative limits to avoid OpenRouter 429 errors
LLM_RATE_LIMITER = TokenBucket(capacity=5, refill_rate=0.5)  # 5 burst, 0.5/sec sustained (1 request every 2 seconds)
SEARCH_RATE_LIMITER = TokenBucket(capacity=3, refill_rate=0.33)  # 3 burst, 1/3/sec sustained (1 request every 3 seconds)
EXTRACTION_RATE_LIMITER = TokenBucket(capacity=8, refill_rate=1.0)  # 8 burst, 1/sec sustained


async def rate_limit_llm_call(func, *args, **kwargs):
    """Rate limit LLM API calls using token bucket."""
    await LLM_RATE_LIMITER.acquire(tokens=1, timeout=30.0)
    return await func(*args, **kwargs)


async def rate_limit_search_call(func, *args, **kwargs):
    """Rate limit search API calls using token bucket."""
    await SEARCH_RATE_LIMITER.acquire(tokens=1, timeout=60.0)
    return await func(*args, **kwargs)


async def rate_limit_extraction_call(func, *args, **kwargs):
    """Rate limit extraction API calls using token bucket."""
    await EXTRACTION_RATE_LIMITER.acquire(tokens=1, timeout=10.0)
    return await func(*args, **kwargs)
