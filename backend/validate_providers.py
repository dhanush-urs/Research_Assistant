import asyncio
import time
import os
import sys
import logging
from typing import Dict, Any

from config import settings
from routing.model_router import model_router, PROFILES
from providers.errors import ProviderError
from llm import get_llm
from graph.builder import build_graph

# Setup basic logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger("validation")

async def test_provider(name: str, task: str):
    logger.info(f"Testing provider {name} with task {task}...")
    start_time = time.time()
    try:
        messages = [{"role": "user", "content": "Return the JSON: {\"status\": \"ok\"}"}]
        
        # We need to manually set the provider routing for this direct test
        original_primary = PROFILES[task].primary_provider
        original_fallbacks = PROFILES[task].fallback_providers
        
        PROFILES[task].primary_provider = name
        PROFILES[task].fallback_providers = []
        
        try:
            res = await model_router.generate(
                task=task,
                messages=messages,
                temperature=0.0
            )
            latency = time.time() - start_time
            logger.info(f"[{name}] SUCCESS. Latency: {latency:.2f}s. Response: {res[:100]}")
            return {"provider": name, "status": "200", "latency": latency, "success": True, "error": None}
        finally:
            PROFILES[task].primary_provider = original_primary
            PROFILES[task].fallback_providers = original_fallbacks
            
    except Exception as e:
        latency = time.time() - start_time
        logger.error(f"[{name}] FAILED. Latency: {latency:.2f}s. Error: {e}")
        return {"provider": name, "status": "error", "latency": latency, "success": False, "error": str(e)}

async def main():
    print("==================================================")
    print("1. PROVIDER SMOKE TEST")
    print("==================================================")
    providers_to_test = ["nvidia", "nvidia_super", "groq", "gemini"]
    for p in providers_to_test:
        if p in model_router.providers:
            await test_provider(p, "REASONING")
        else:
            logger.warning(f"Provider {p} is not registered in model_router.")

if __name__ == "__main__":
    asyncio.run(main())
