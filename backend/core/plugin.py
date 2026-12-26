"""
Core plugin system for Research OS.

All plugins implement a common interface for lifecycle management,
health monitoring, and capability declaration.
"""

from abc import ABC, abstractmethod
from enum import Enum
from typing import Dict, Any, List, Optional, Set
from datetime import datetime, timezone
from pydantic import BaseModel, Field
import asyncio


class PluginStatus(Enum):
    """Status of a plugin instance"""
    UNINITIALIZED = "uninitialized"
    INITIALIZING = "initializing"
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SHUTTING_DOWN = "shutting_down"
    TERMINATED = "terminated"


class Permission(Enum):
    """Permissions that plugins can request"""
    # Network permissions
    INTERNET_ACCESS = "internet_access"
    API_CALL = "api_call"
    
    # Filesystem permissions
    FILE_READ = "file_read"
    FILE_WRITE = "file_write"
    FILE_DELETE = "file_delete"
    
    # Database permissions
    DATABASE_READ = "database_read"
    DATABASE_WRITE = "database_write"
    DATABASE_DELETE = "database_delete"
    
    # System permissions
    PROCESS_EXECUTE = "process_execute"
    SYSTEM_CONFIG = "system_config"
    
    # External service permissions
    EXTERNAL_API = "external_api"
    CLOUD_STORAGE = "cloud_storage"


class PluginConfig(BaseModel):
    """Configuration for a plugin"""
    plugin_id: str
    plugin_type: str
    enabled: bool = True
    config: Dict[str, Any] = Field(default_factory=dict)
    dependencies: List[str] = Field(default_factory=list)
    permissions: List[str] = Field(default_factory=list)
    timeout_seconds: int = 300
    max_retries: int = 3
    priority: int = 0


class PluginMetadata(BaseModel):
    """Metadata about a plugin"""
    plugin_id: str
    plugin_type: str
    name: str
    version: str
    description: str
    author: str
    dependencies: List[str] = Field(default_factory=list)
    permissions: List[Permission] = Field(default_factory=list)
    capabilities: Dict[str, Any] = Field(default_factory=dict)
    tags: List[str] = Field(default_factory=list)


class PluginHealth(BaseModel):
    """Health status of a plugin"""
    plugin_id: str
    status: PluginStatus
    last_check: datetime
    uptime_seconds: float = 0.0
    error_count: int = 0
    last_error: Optional[str] = None
    memory_mb: float = 0.0
    cpu_percent: float = 0.0
    latency_ms: float = 0.0


class Plugin(ABC):
    """
    Base interface for all Research OS plugins.
    
    All plugins must implement this interface to be registered
    with the plugin system.
    """
    
    def __init__(self, config: PluginConfig):
        self.config = config
        self._status = PluginStatus.UNINITIALIZED
        self._health = PluginHealth(
            plugin_id=config.plugin_id,
            status=PluginStatus.UNINITIALIZED,
            last_check=datetime.now(timezone.utc)
        )
        self._start_time: Optional[datetime] = None
        self._error_count = 0
    
    @property
    def plugin_id(self) -> str:
        """Unique plugin identifier"""
        return self.config.plugin_id
    
    @property
    def plugin_type(self) -> str:
        """Plugin type: agent, tool, model, provider, etc."""
        return self.config.plugin_type
    
    @property
    def status(self) -> PluginStatus:
        """Current plugin status"""
        return self._status
    
    @property
    def health(self) -> PluginHealth:
        """Current plugin health"""
        return self._health
    
    @abstractmethod
    async def metadata(self) -> PluginMetadata:
        """
        Return plugin metadata.
        
        Returns:
            PluginMetadata with plugin information
        """
        pass
    
    @abstractmethod
    async def initialize(self) -> None:
        """
        Initialize the plugin.
        
        Called once when the plugin is first registered.
        Should set up resources, validate configuration, and prepare for execution.
        """
        pass
    
    @abstractmethod
    async def shutdown(self) -> None:
        """
        Shutdown the plugin gracefully.
        
        Called when the plugin is being unregistered or the system is shutting down.
        Should clean up resources, close connections, and save state.
        """
        pass
    
    @abstractmethod
    async def health_check(self) -> PluginHealth:
        """
        Check the health of the plugin.
        
        Returns:
            PluginHealth with current status and metrics
        """
        pass
    
    @abstractmethod
    async def validate(self) -> bool:
        """
        Validate plugin state and configuration.
        
        Returns:
            True if plugin is valid, False otherwise
        """
        pass
    
    @abstractmethod
    async def capabilities(self) -> Dict[str, Any]:
        """
        Return plugin capabilities.
        
        Returns:
            Dict of capability names to capability details
        """
        pass
    
    @abstractmethod
    async def dependencies(self) -> List[str]:
        """
        Return list of plugin dependencies.
        
        Returns:
            List of plugin IDs this plugin depends on
        """
        pass
    
    def _update_status(self, status: PluginStatus) -> None:
        """Update plugin status"""
        self._status = status
        self._health.status = status
        self._health.last_check = datetime.now(timezone.utc)
    
    def _record_error(self, error: str) -> None:
        """Record an error"""
        self._error_count += 1
        self._health.error_count = self._error_count
        self._health.last_error = error
        self._health.last_check = datetime.now(timezone.utc)
    
    def _update_uptime(self) -> None:
        """Update uptime calculation"""
        if self._start_time:
            now = datetime.now(timezone.utc)
            start = self._start_time if self._start_time.tzinfo else self._start_time.replace(tzinfo=timezone.utc)
            self._health.uptime_seconds = (now - start).total_seconds()


class PluginError(Exception):
    """Base exception for plugin errors"""
    def __init__(self, plugin_id: str, message: str):
        self.plugin_id = plugin_id
        self.message = message
        super().__init__(f"[{plugin_id}] {message}")


class PluginInitializationError(PluginError):
    """Raised when plugin initialization fails"""
    pass


class PluginExecutionError(PluginError):
    """Raised when plugin execution fails"""
    pass


class PluginValidationError(PluginError):
    """Raised when plugin validation fails"""
    pass


class PluginDependencyError(PluginError):
    """Raised when plugin dependencies are not satisfied"""
    pass


class PluginPermissionError(PluginError):
    """Raised when plugin lacks required permissions"""
    pass
