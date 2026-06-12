from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    openrouter_api_key: str = "sk-or-v1-dummy"
    tavily_api_key: str = "tvly-dummytokentest"
    
    # Model Routing Config
    planner_model: str = "openrouter/free"
    intent_model: str = "openrouter/free"
    claim_model: str = "openrouter/free"
    verify_model: str = "openrouter/free"
    analyst_model: str = "openrouter/free"
    writer_model: str = "openrouter/free"
    mapper_model: str = "openrouter/free"
    search_model: str = "openrouter/free"
    extractor_model: str = "openrouter/free"
    compressor_model: str = "openrouter/free"
    
    cors_origins: list[str] = ["http://localhost:3000"]
    storage_path: str = "storage/sessions.json"
    max_analyst_sources: int = 10
    max_analyst_words: int = 5000
    max_writer_words: int = 6000
    clusterer_model: str = "openrouter/free"

    model_config = SettingsConfigDict(env_file="../.env", env_file_encoding="utf-8")

settings = Settings()
