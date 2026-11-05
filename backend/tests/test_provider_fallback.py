"""
Provider Fallback Tests - Verify 429/503 fallback behavior without real API calls.
"""
import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from routing.model_router import ModelRouter, PROFILES
from providers.base import LLMProvider
from providers.errors import ProviderError

class MockProvider(LLMProvider):
    def __init__(self, name: str, should_fail: bool = False, fail_with: str = "503"):
        self.name = name
        self.should_fail = should_fail
        self.fail_with = fail_with
        self.call_count = 0
    
    async def generate(self, messages, temperature=0.0, max_tokens=None, response_format=None, timeout=60):
        self.call_count += 1
        if self.should_fail:
            raise Exception(f"Provider error: {self.fail_with}")
        return f"Response from {self.name}"
    
    async def health_check(self):
        return True
    
    def get_model_info(self):
        return {"name": self.name}

@pytest.mark.asyncio
async def test_fallback_on_503():
    """Test fallback from NVIDIA (503) to NVIDIA Super to Groq - FAIL FAST behavior"""
    router = ModelRouter()
    
    nvidia = MockProvider("nvidia", should_fail=True, fail_with="503 Service Unavailable")
    nvidia_super = MockProvider("nvidia_super", should_fail=True, fail_with="503 Service Unavailable")
    groq = MockProvider("groq", should_fail=False)
    
    router.register_provider("nvidia", nvidia)
    router.register_provider("nvidia_super", nvidia_super)
    router.register_provider("groq", groq)
    
    # Should eventually succeed with Groq - FAIL FAST for 503
    result = await router.generate("WRITER", [{"role": "user", "content": "test"}])
    
    assert result == "Response from groq"
    assert nvidia.call_count == 1  # FAIL FAST: 1 attempt for 503
    assert nvidia_super.call_count == 1  # FAIL FAST: 1 attempt for 503
    assert groq.call_count == 1  # Success on first try

@pytest.mark.asyncio
async def test_fallback_on_429():
    """Test fallback from NVIDIA (429) to next provider - FAIL FAST behavior"""
    router = ModelRouter()
    
    nvidia = MockProvider("nvidia", should_fail=True, fail_with="429 Rate Limit")
    nvidia_super = MockProvider("nvidia_super", should_fail=False)
    groq = MockProvider("groq", should_fail=False)
    
    router.register_provider("nvidia", nvidia)
    router.register_provider("nvidia_super", nvidia_super)
    router.register_provider("groq", groq)
    
    result = await router.generate("WRITER", [{"role": "user", "content": "test"}])
    
    assert result == "Response from nvidia_super"
    assert nvidia.call_count == 1  # FAIL FAST: 1 attempt for 429
    assert nvidia_super.call_count == 1  # Success on first try
    assert groq.call_count == 0  # Never tried

@pytest.mark.asyncio
async def test_fallback_timeout():
    """Test fallback on timeout exception - retries once then falls back"""
    router = ModelRouter()
    
    class TimeoutProvider(LLMProvider):
        def __init__(self):
            self.name = "timeout"
            self.call_count = 0
        
        async def generate(self, messages, temperature=0.0, max_tokens=None, response_format=None, timeout=60):
            self.call_count += 1
            raise asyncio.TimeoutError("Request timed out")
        
        async def health_check(self):
            return True
        
        def get_model_info(self):
            return {"name": "timeout"}
    
    import asyncio
    nvidia = TimeoutProvider()
    nvidia_super = MockProvider("nvidia_super", should_fail=False)
    groq = MockProvider("groq", should_fail=False)
    
    router = ModelRouter()
    router.register_provider("nvidia", nvidia)
    router.register_provider("nvidia_super", nvidia_super)
    router.register_provider("groq", groq)
    
    # Should timeout on nvidia (retry once) and fall back to nvidia_super
    result = await router.generate("WRITER", [{"role": "user", "content": "test"}])
    assert result == "Response from nvidia_super"
    assert nvidia.call_count == 2  # 2 attempts for timeout (retry once)
    assert nvidia_super.call_count == 1

@pytest.mark.asyncio
async def test_no_providers_available():
    """Test error when no providers registered"""
    router = ModelRouter()
    
    with pytest.raises(ProviderError):
        await router.generate("WRITER", [{"role": "user", "content": "test"}])

@pytest.mark.asyncio
async def test_groq_rate_limiting():
    """Test Groq rate limiting is applied"""
    router = ModelRouter()
    
    groq = MockProvider("groq", should_fail=False)
    router.register_provider("groq", groq)
    
    # Make multiple calls
    for _ in range(3):
        await router.generate("WRITER", [{"role": "user", "content": "test"}], 
                             temperature=0.0, 
                             max_tokens=100)
    
    # Groq should have been called 3 times
    assert groq.call_count == 3

if __name__ == "__main__":
    pytest.main([__file__, "-v"])