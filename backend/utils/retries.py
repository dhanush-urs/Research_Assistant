import asyncio
import logging

logger = logging.getLogger(__name__)

async def with_retries(func, max_retries=3, base_delay=1, *args, **kwargs):
    """
    Execute an async function with exponential backoff retries.
    Delays are base_delay * (2 ^ attempt).
    """
    last_exception = None
    for attempt in range(max_retries):
        try:
            return await func(*args, **kwargs)
        except Exception as e:
            last_exception = e
            if attempt < max_retries - 1:
                delay = base_delay * (2 ** attempt)
                logger.warning(f"Attempt {attempt+1} failed for {func.__name__}: {str(e)}. Retrying in {delay}s...")
                await asyncio.sleep(delay)
            else:
                logger.error(f"All {max_retries} attempts failed for {func.__name__}.")
    raise last_exception
