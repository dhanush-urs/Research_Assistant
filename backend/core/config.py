"""
Configuration system for Research OS.

Centralizes configuration with support for multiple environments
and feature flags.
"""

import os
from pathlib import Path
from typing import Dict, Any, Optional
from enum import Enum
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
import json
import logging

logger = logging.getLogger(__name__)


class Environment(str, Enum):
    """Environment types"""
    DEVELOPMENT = "development"
    TESTING = "testing"
    STAGING = "staging"
    PRODUCTION = "production"


class DatabaseConfig(BaseModel):
    """Database configuration"""
    url: str = "sqlite:///./data/research_os.db"
    pool_size: int = 5
    max_overflow: int = 10
    echo: bool = False


class RedisConfig(BaseModel):
    """Redis configuration"""
    url: str = "redis://localhost:6379/0"
    max_connections: int = 50
    socket_timeout: int = 5


class VectorDBConfig(BaseModel):
    """Vector database configuration"""
    type: str = "chromadb"
    persist_directory: str = "./data/vectordb"
    collection_name: str = "research_os"


class APIConfig(BaseModel):
    """API configuration"""
    host: str = "0.0.0.0"
    port: int = 8000
    workers: int = 4
    reload: bool = False
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    api_key_required: bool = False


class LLMConfig(BaseModel):
    """LLM provider configuration"""
    default_provider: str = "openrouter"
    default_model: str = "openrouter/free"
    temperature: float = 0.7
    max_tokens: int = 2000
    timeout: int = 60
    max_retries: int = 3


class ProviderConfig(BaseModel):
    """External provider configuration"""
    tavily_api_key: str = ""
    openrouter_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""


class PluginConfig(BaseModel):
    """Plugin system configuration"""
    plugin_directory: str = "./plugins"
    auto_discover: bool = True
    hot_reload: bool = False
    validation_strict: bool = True


class FeatureFlags(BaseModel):
    """Feature flags"""
    enable_vector_search: bool = True
    enable_academic_search: bool = True
    enable_pdf_processing: bool = True
    enable_experiment_planning: bool = False
    enable_podcast_generation: bool = False
    enable_presentation_generation: bool = False
    enable_research_chat: bool = False


class MonitoringConfig(BaseModel):
    """Monitoring configuration"""
    enable_metrics: bool = True
    enable_tracing: bool = True
    metrics_port: int = 9090
    log_level: str = "INFO"
    log_format: str = "json"


class Settings(BaseSettings):
    """Main settings class"""
    
    # Environment
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    
    # Component configurations
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    vector_db: VectorDBConfig = Field(default_factory=VectorDBConfig)
    api: APIConfig = Field(default_factory=APIConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    providers: ProviderConfig = Field(default_factory=ProviderConfig)
    plugins: PluginConfig = Field(default_factory=PluginConfig)
    features: FeatureFlags = Field(default_factory=FeatureFlags)
    monitoring: MonitoringConfig = Field(default_factory=MonitoringConfig)
    
    # Paths
    base_path: Path = Field(default_factory=lambda: Path(__file__).parent.parent)
    data_path: Path = Field(default_factory=lambda: Path("./data"))
    storage_path: Path = Field(default_factory=lambda: Path("./storage"))
    logs_path: Path = Field(default_factory=lambda: Path("./logs"))
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore"
    )
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Ensure paths exist
        self.data_path.mkdir(parents=True, exist_ok=True)
        self.storage_path.mkdir(parents=True, exist_ok=True)
        self.logs_path.mkdir(parents=True, exist_ok=True)
    
    def is_development(self) -> bool:
        """Check if running in development"""
        return self.environment == Environment.DEVELOPMENT
    
    def is_production(self) -> bool:
        """Check if running in production"""
        return self.environment == Environment.PRODUCTION
    
    def is_testing(self) -> bool:
        """Check if running in testing"""
        return self.environment == Environment.TESTING
    
    def get_database_url(self) -> str:
        """Get database URL for SQLAlchemy"""
        if self.is_testing():
            return "sqlite:///./test.db"
        return self.database.url
    
    def get_log_level(self) -> int:
        """Get Python logging level"""
        level_map = {
            "DEBUG": logging.DEBUG,
            "INFO": logging.INFO,
            "WARNING": logging.WARNING,
            "ERROR": logging.ERROR,
            "CRITICAL": logging.CRITICAL
        }
        return level_map.get(self.monitoring.log_level, logging.INFO)


# Global settings instance
settings = Settings()


def load_config_from_file(config_path: str) -> Settings:
    """
    Load settings from a JSON configuration file.
    
    Args:
        config_path: Path to configuration file
        
    Returns:
        Settings instance
    """
    with open(config_path, 'r') as f:
        config_data = json.load(f)
    return Settings(**config_data)


def save_config_to_file(settings: Settings, config_path: str) -> None:
    """
    Save settings to a JSON configuration file.
    
    Args:
        settings: Settings instance
        config_path: Path to save configuration
    """
    with open(config_path, 'w') as f:
        json.dump(settings.model_dump(), f, indent=2)
