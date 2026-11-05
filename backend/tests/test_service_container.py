"""
Tests for the service container.
"""

import pytest
import asyncio

from core.service_container import (
    ServiceContainer,
    ServiceNotFoundError
)


class MockService:
    """Test service class"""
    def __init__(self, value: str):
        self.value = value


class AsyncMockService:
    """Test async service class"""
    def __init__(self, value: str):
        self.value = value
    
    async def initialize(self):
        await asyncio.sleep(0.01)
        return self


class TestServiceContainer:
    """Test suite for ServiceContainer"""
    
    @pytest.fixture
    def container(self):
        """Fixture for service container"""
        return ServiceContainer()
    
    @pytest.mark.asyncio
    async def test_register_service(self, container):
        """Test service registration"""
        service = MockService("test_value")
        await container.register("test_service", service)
        
        assert container.has("test_service")
    
    @pytest.mark.asyncio
    async def test_resolve_service(self, container):
        """Test service resolution"""
        service = MockService("test_value")
        await container.register("test_service", service)
        
        resolved = await container.resolve("test_service")
        
        assert resolved is service
        assert resolved.value == "test_value"
    
    @pytest.mark.asyncio
    async def test_resolve_nonexistent_service(self, container):
        """Test resolving non-existent service"""
        with pytest.raises(ServiceNotFoundError):
            await container.resolve("nonexistent_service")
    
    @pytest.mark.asyncio
    async def test_resolve_optional_service(self, container):
        """Test optional service resolution"""
        resolved = await container.resolve_optional("nonexistent_service")
        assert resolved is None
        
        service = MockService("test_value")
        await container.register("test_service", service)
        
        resolved = await container.resolve_optional("test_service")
        assert resolved is service
    
    @pytest.mark.asyncio
    async def test_register_factory(self, container):
        """Test factory registration"""
        def factory():
            return MockService("factory_value")
        
        container.register_factory("test_service", factory)
        
        assert container.has("test_service")
    
    @pytest.mark.asyncio
    async def test_resolve_from_factory(self, container):
        """Test resolving from factory"""
        def factory():
            return MockService("factory_value")
        
        container.register_factory("test_service", factory)
        
        resolved = await container.resolve("test_service")
        
        assert resolved.value == "factory_value"
    
    @pytest.mark.asyncio
    async def test_resolve_async_factory(self, container):
        """Test resolving from async factory"""
        async def async_factory():
            service = AsyncMockService("async_value")
            await service.initialize()
            return service
        
        container.register_factory("async_service", async_factory)
        
        resolved = await container.resolve("async_service")
        
        assert isinstance(resolved, AsyncMockService)
        assert resolved.value == "async_value"
    
    @pytest.mark.asyncio
    async def test_singleton_behavior(self, container):
        """Test singleton behavior"""
        call_count = 0
        
        def factory():
            nonlocal call_count
            call_count += 1
            return MockService(f"call_{call_count}")
        
        container.register_factory("test_service", factory, singleton=True)
        
        # Resolve multiple times
        resolved1 = await container.resolve("test_service")
        resolved2 = await container.resolve("test_service")
        
        assert resolved1 is resolved2
        assert call_count == 1  # Factory called only once
    
    @pytest.mark.asyncio
    async def test_non_singleton_behavior(self, container):
        """Test non-singleton behavior"""
        call_count = 0
        
        def factory():
            nonlocal call_count
            call_count += 1
            return MockService(f"call_{call_count}")
        
        container.register_factory("test_service", factory, singleton=False)
        
        # Resolve multiple times
        resolved1 = await container.resolve("test_service")
        resolved2 = await container.resolve("test_service")
        
        assert resolved1 is not resolved2
        assert call_count == 2  # Factory called each time
    
    @pytest.mark.asyncio
    async def test_unregister_service(self, container):
        """Test service unregistration"""
        service = MockService("test_value")
        await container.register("test_service", service)
        
        assert container.has("test_service")
        
        await container.unregister("test_service")
        
        assert not container.has("test_service")
    
    @pytest.mark.asyncio
    async def test_get_registered_services(self, container):
        """Test getting registered services"""
        await container.register("service1", MockService("value1"))
        await container.register("service2", MockService("value2"))
        container.register_factory("service3", lambda: MockService("value3"))
        
        services = container.get_registered_services()
        
        assert len(services) == 3
        assert "service1" in services
        assert "service2" in services
        assert "service3" in services
    
    @pytest.mark.asyncio
    async def test_clear(self, container):
        """Test clearing container"""
        await container.register("service1", MockService("value1"))
        await container.register("service2", MockService("value2"))
        
        assert len(container.get_registered_services()) == 2
        
        await container.clear()
        
        assert len(container.get_registered_services()) == 0
