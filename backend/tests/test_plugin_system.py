"""
Tests for the core plugin system.
"""

import pytest
import asyncio
from datetime import datetime, timezone
from unittest.mock import Mock, AsyncMock

from core.plugin import (
    Plugin,
    PluginConfig,
    PluginStatus,
    PluginMetadata,
    PluginHealth,
    Permission,
    PluginError,
    PluginInitializationError,
    PluginValidationError,
    PluginDependencyError,
    PluginPermissionError
)


class MockPlugin(Plugin):
    """Mock plugin for testing"""
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._initialized = False
        self._shutdown_called = False
    
    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.config.plugin_id,
            plugin_type=self.config.plugin_type,
            name="Mock Plugin",
            version="1.0.0",
            description="A mock plugin for testing",
            author="Test",
            dependencies=self.config.dependencies,
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={"test": True},
            tags=["test"]
        )
    
    async def initialize(self) -> None:
        self._initialized = True
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        self._shutdown_called = True
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> PluginHealth:
        self._update_uptime()
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.now(timezone.utc),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=10.0,
            cpu_percent=1.0,
            latency_ms=50.0
        )
    
    async def validate(self) -> bool:
        return self._initialized
    
    async def capabilities(self) -> dict:
        return {"test": True}
    
    async def dependencies(self) -> list:
        return self.config.dependencies


@pytest.fixture
def plugin_config():
    """Fixture for plugin configuration"""
    return PluginConfig(
        plugin_id="test_plugin",
        plugin_type="test",
        enabled=True,
        dependencies=[],
        permissions=[Permission.INTERNET_ACCESS]
    )


@pytest.fixture
def mock_plugin(plugin_config):
    """Fixture for mock plugin"""
    return MockPlugin(plugin_config)


class TestPlugin:
    """Test suite for Plugin base class"""
    
    @pytest.mark.asyncio
    async def test_plugin_initialization(self, mock_plugin):
        """Test plugin initialization"""
        await mock_plugin.initialize()
        assert mock_plugin._initialized
        assert mock_plugin.status == PluginStatus.IDLE
    
    @pytest.mark.asyncio
    async def test_plugin_shutdown(self, mock_plugin):
        """Test plugin shutdown"""
        await mock_plugin.initialize()
        await mock_plugin.shutdown()
        assert mock_plugin._shutdown_called
        assert mock_plugin.status == PluginStatus.TERMINATED
    
    @pytest.mark.asyncio
    async def test_plugin_health_check(self, mock_plugin):
        """Test plugin health check"""
        await mock_plugin.initialize()
        health = await mock_plugin.health_check()
        assert health.plugin_id == mock_plugin.plugin_id
        assert health.status == PluginStatus.IDLE
        assert health.uptime_seconds >= 0
    
    @pytest.mark.asyncio
    async def test_plugin_validation(self, mock_plugin):
        """Test plugin validation"""
        assert not await mock_plugin.validate()
        await mock_plugin.initialize()
        assert await mock_plugin.validate()
    
    @pytest.mark.asyncio
    async def test_plugin_metadata(self, mock_plugin):
        """Test plugin metadata"""
        metadata = await mock_plugin.metadata()
        assert metadata.plugin_id == mock_plugin.plugin_id
        assert metadata.plugin_type == mock_plugin.plugin_type
        assert metadata.name == "Mock Plugin"
        assert metadata.version == "1.0.0"
    
    @pytest.mark.asyncio
    async def test_plugin_capabilities(self, mock_plugin):
        """Test plugin capabilities"""
        capabilities = await mock_plugin.capabilities()
        assert capabilities == {"test": True}
    
    @pytest.mark.asyncio
    async def test_plugin_dependencies(self, mock_plugin):
        """Test plugin dependencies"""
        deps = await mock_plugin.dependencies()
        assert deps == []
        
        # Test with dependencies
        config_with_deps = PluginConfig(
            plugin_id="test_plugin",
            plugin_type="test",
            dependencies=["dep1", "dep2"]
        )
        plugin_with_deps = MockPlugin(config_with_deps)
        deps = await plugin_with_deps.dependencies()
        assert deps == ["dep1", "dep2"]
    
    def test_plugin_id_property(self, mock_plugin):
        """Test plugin_id property"""
        assert mock_plugin.plugin_id == "test_plugin"
    
    def test_plugin_type_property(self, mock_plugin):
        """Test plugin_type property"""
        assert mock_plugin.plugin_type == "test"
    
    def test_status_property(self, mock_plugin):
        """Test status property"""
        assert mock_plugin.status == PluginStatus.UNINITIALIZED
    
    def test_health_property(self, mock_plugin):
        """Test health property"""
        health = mock_plugin.health
        assert health.plugin_id == "test_plugin"
        assert health.status == PluginStatus.UNINITIALIZED
    
    def test_error_recording(self, mock_plugin):
        """Test error recording"""
        mock_plugin._record_error("Test error")
        assert mock_plugin._health.error_count == 1
        assert mock_plugin._health.last_error == "Test error"


class TestPluginConfig:
    """Test suite for PluginConfig"""
    
    def test_plugin_config_creation(self):
        """Test plugin configuration creation"""
        config = PluginConfig(
            plugin_id="test",
            plugin_type="agent",
            enabled=True,
            dependencies=["dep1"],
            permissions=[Permission.INTERNET_ACCESS]
        )
        assert config.plugin_id == "test"
        assert config.plugin_type == "agent"
        assert config.enabled is True
        assert config.dependencies == ["dep1"]
        assert Permission.INTERNET_ACCESS.value in config.permissions


class TestPluginMetadata:
    """Test suite for PluginMetadata"""
    
    def test_plugin_metadata_creation(self):
        """Test plugin metadata creation"""
        metadata = PluginMetadata(
            plugin_id="test",
            plugin_type="agent",
            name="Test Agent",
            version="1.0.0",
            description="A test agent",
            author="Test Author",
            dependencies=["dep1"],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={"test": True},
            tags=["test"]
        )
        assert metadata.plugin_id == "test"
        assert metadata.plugin_type == "agent"
        assert metadata.name == "Test Agent"
        assert metadata.version == "1.0.0"


class TestPluginHealth:
    """Test suite for PluginHealth"""
    
    def test_plugin_health_creation(self):
        """Test plugin health creation"""
        health = PluginHealth(
            plugin_id="test",
            status=PluginStatus.IDLE,
            last_check=datetime.now(timezone.utc),
            uptime_seconds=100.0,
            error_count=0,
            memory_mb=50.0,
            cpu_percent=5.0,
            latency_ms=100.0
        )
        assert health.plugin_id == "test"
        assert health.status == PluginStatus.IDLE
        assert health.uptime_seconds == 100.0


class TestPluginExceptions:
    """Test suite for plugin exceptions"""
    
    def test_plugin_error(self):
        """Test PluginError"""
        error = PluginError("test_plugin", "Test error message")
        assert str(error) == "[test_plugin] Test error message"
        assert error.plugin_id == "test_plugin"
        assert error.message == "Test error message"
    
    def test_plugin_initialization_error(self):
        """Test PluginInitializationError"""
        error = PluginInitializationError("test_plugin", "Init failed")
        assert isinstance(error, PluginError)
    
    def test_plugin_validation_error(self):
        """Test PluginValidationError"""
        error = PluginValidationError("test_plugin", "Validation failed")
        assert isinstance(error, PluginError)
    
    def test_plugin_dependency_error(self):
        """Test PluginDependencyError"""
        error = PluginDependencyError("test_plugin", "Dependency missing")
        assert isinstance(error, PluginError)
    
    def test_plugin_permission_error(self):
        """Test PluginPermissionError"""
        error = PluginPermissionError("test_plugin", "Permission denied")
        assert isinstance(error, PluginError)
