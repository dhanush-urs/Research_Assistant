from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    openrouter_api_key: str = "sk-or-v1-dummy"
    tavily_api_key: str = "tvly-dummytokentest"
    gemini_api_key: str = ""
    gemini_default_model: str = "gemini-1.5-pro"
    groq_api_key: str = ""
    groq_default_model: str = "openai/gpt-oss-120b"
    nvidia_api_key: str = ""
    nvidia_default_model: str = "nvidia/nemotron-3-ultra-550b-a55b"
    model_router_enabled: bool = True
    model_router_default_provider: str = "nvidia"
    
    # Model Routing Config — using valid OpenRouter free models
    planner_model: str = "google/gemma-4-31b-it:free"
    intent_model: str = "google/gemma-4-31b-it:free"
    claim_model: str = "nvidia/nemotron-3-nano-30b-a3b:free"
    verify_model: str = "nvidia/nemotron-3-nano-30b-a3b:free"
    analyst_model: str = "google/gemma-4-31b-it:free"
    writer_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    mapper_model: str = "nvidia/nemotron-3-nano-30b-a3b:free"
    search_model: str = "nvidia/nemotron-3-nano-30b-a3b:free"
    extractor_model: str = "nvidia/nemotron-3-nano-30b-a3b:free"
    compressor_model: str = "nvidia/nemotron-3-nano-30b-a3b:free"
    
    cors_origins: list[str] = ["http://localhost:3000"]
    storage_path: str = "storage/sessions.json"
    max_analyst_sources: int = 10
    max_analyst_words: int = 5000
    max_writer_words: int = 6000
    clusterer_model: str = "nvidia/nemotron-3-nano-30b-a3b:free"

    model_config = SettingsConfigDict(env_file="../.env", env_file_encoding="utf-8")

settings = Settings()