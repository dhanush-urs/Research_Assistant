from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    gemini_api_key: str
    tavily_api_key: str = "tvly-dummytokentest" # Default to dummy so server doesn't crash if missing
    model_name: str = "gemini-2.5-flash"
    cors_origins: list[str] = ["http://localhost:3000"]
    storage_path: str = "storage/sessions.json"

    model_config = SettingsConfigDict(env_file="../.env", env_file_encoding="utf-8")

settings = Settings()
