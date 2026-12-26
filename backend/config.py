import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    # Provider API keys — loaded from environment or root .env (never hardcoded)
    openrouter_api_key: str = ""
    tavily_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    nvidia_api_key: str = ""

    # Verified free-tier model defaults (override via .env)
    # Note: nvidia/nemotron-3-ultra-550b-a55b returned 404 for the current account;
    # nvidia/nemotron-3-super-120b-a12b returned 410 Gone (EOL 2026-10-03).
    nvidia_default_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    nvidia_super_model: str = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
    gemini_default_model: str = "gemini-3.5-flash-lite"
    groq_default_model: str = "openai/gpt-oss-120b"
    groq_fast_model: str = "openai/gpt-oss-20b"
    openrouter_default_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"

    model_router_enabled: bool = True
    model_router_default_provider: str = "nvidia"

    # Legacy per-stage model fields kept for backwards compatibility
    planner_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    intent_model: str = "gemini-3.5-flash-lite"
    claim_model: str = "gemini-3.5-flash-lite"
    verify_model: str = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
    analyst_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    writer_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    mapper_model: str = "gemini-3.5-flash-lite"
    search_model: str = "openai/gpt-oss-20b"
    extractor_model: str = "gemini-3.5-flash-lite"
    compressor_model: str = "gemini-3.5-flash-lite"
    clusterer_model: str = "openai/gpt-oss-20b"

    # Network & CORS
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # Persistence paths (anchored relative to backend/)
    storage_path: str = str(Path(__file__).resolve().parent / "storage" / "sessions.json")
    data_dir: str = str(Path(__file__).resolve().parent / "data")

    # Pipeline tuning & safety limits
    max_analyst_sources: int = 10
    max_analyst_words: int = 5000
    max_writer_words: int = 6000
    max_extraction_concurrency: int = 6
    writer_concurrency: int = 4
    claim_extraction_concurrency: int = 4
    max_download_bytes: int = 5 * 1024 * 1024  # 5 MiB per fetched document
    pdf_max_pages: int = 20
    enable_academic_search: bool = True
    min_extraction_quality: int = 10
    api_key_auth: str = ""  # Optional bearer/X-API-Key guard for production deployments
    openalex_email: str = ""  # Optional polite-pool email (no API key needed)
    crossref_mailto: str = ""  # Optional polite-pool mailto (no API key needed)

    # Provider-specific rate limits (verified against live 429 headers)
    groq_rpm_limit: int = 20
    groq_fast_rpm_limit: int = 10  # Observed live limit on openai/gpt-oss-20b free tier
    groq_tpm_limit: int = 7500  # Leave headroom under Groq's 8000 TPM limit
    groq_min_delay_seconds: float = 3.0
    groq_fast_min_delay_seconds: float = 6.0
    gemini_rpm_limit: int = 12  # Leave headroom under Gemini free-tier burst limit
    gemini_min_delay_seconds: float = 1.5

    # Optional external reader
    jina_api_key: str = ""

    model_config = SettingsConfigDict(
        env_file=str(_ROOT_ENV),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        # Opt-in PREFER_DOTENV=1 (set by ./strt for local dev) prevents stale shell
        # profile exports from overriding .env. Standard deployments keep OS env precedence.
        if os.getenv("PREFER_DOTENV", "").strip().lower() in ("1", "true", "yes"):
            return (init_settings, dotenv_settings, env_settings, file_secret_settings)
        return (init_settings, env_settings, dotenv_settings, file_secret_settings)


settings = Settings()
