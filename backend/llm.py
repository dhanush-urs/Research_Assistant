from langchain_openai import ChatOpenAI
from config import settings

def get_llm(model_id: str, temperature: float = 0.0):
    """
    Creates a unified OpenRouter LLM client with fallback routing and high retries to survive 429 rate limits.
    """
    primary = ChatOpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key=settings.openrouter_api_key,
        model=model_id,
        temperature=temperature,
        max_retries=5
    )
    
    fallback_models = [
        "meta-llama/llama-3.2-3b-instruct:free",
        "google/gemma-4-31b-it:free",
        "qwen/qwen3-coder:free",
        "nvidia/nemotron-3-nano-30b-a3b:free"
    ]
    
    fallbacks = [
        ChatOpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=settings.openrouter_api_key,
            model=m,
            temperature=temperature,
            max_retries=5
        ) for m in fallback_models if m != model_id
    ]
    
    return primary.with_fallbacks(fallbacks)
