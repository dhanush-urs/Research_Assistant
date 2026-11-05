"""
Service Container for dependency injection.

Provides centralized dependency resolution to eliminate direct imports
between modules.
"""

import asyncio
from typing import Dict, Any, Type, TypeVar, Optional, Callable, List
from abc import ABC, abstractmethod
import logging

logger = logging.getLogger(__name__)

T = TypeVar('T')


class ServiceNotFoundError(Exception):
    """Raised when a requested service is not found"""
    def __init__(self, service_type: str):
        self.service_type = service_type
        super().__init__(f"Service not found: {service_type}")


class ServiceContainer:
    """
    Dependency injection container for Research OS.
    
    Services are registered by type or name and resolved through
    the container. This eliminates direct imports between modules.
    """
    
    def __init__(self):
        self._services: Dict[str, Any] = {}
        self._factories: Dict[str, Callable] = {}
        self._singletons: Dict[str, bool] = {}
        self._lock = asyncio.Lock()
    
    async def register(
        self,
        service_type: str,
        instance: Any,
        singleton: bool = True
    ) -> None:
        """
        Register a service instance.
        
        Args:
            service_type: Type or name of the service
            instance: Service instance
            singleton: Whether this is a singleton instance
        """
        async with self._lock:
            self._services[service_type] = instance
            self._singletons[service_type] = singleton
            logger.debug(f"Registered service: {service_type}")
    
    def register_factory(
        self,
        service_type: str,
        factory: Callable,
        singleton: bool = True
    ) -> None:
        """
        Register a factory function for lazy service creation.
        
        Args:
            service_type: Type or name of the service
            factory: Factory function to create the service
            singleton: Whether this is a singleton service
        """
        self._factories[service_type] = factory
        self._singletons[service_type] = singleton
        logger.debug(f"Registered factory: {service_type}")
    
    async def resolve(self, service_type: str) -> Any:
        """
        Resolve a service by type or name.
        
        Args:
            service_type: Type or name of the service
            
        Returns:
            Service instance
            
        Raises:
            ServiceNotFoundError: If service is not registered
        """
        async with self._lock:
            # Check if already instantiated
            if service_type in self._services:
                return self._services[service_type]
            
            # Check if factory exists
            if service_type in self._factories:
                factory = self._factories[service_type]
                instance = factory()
                
                if asyncio.iscoroutine(instance):
                    instance = await instance
                
                # Store if singleton
                if self._singletons.get(service_type, True):
                    self._services[service_type] = instance
                
                logger.debug(f"Resolved service: {service_type}")
                return instance
            
            raise ServiceNotFoundError(service_type)
    
    async def resolve_optional(self, service_type: str) -> Optional[Any]:
        """
        Resolve a service, returning None if not found.
        
        Args:
            service_type: Type or name of the service
            
        Returns:
            Service instance or None
        """
        try:
            return await self.resolve(service_type)
        except ServiceNotFoundError:
            return None
    
    def has(self, service_type: str) -> bool:
        """Check if a service is registered"""
        return service_type in self._services or service_type in self._factories
    
    async def unregister(self, service_type: str) -> None:
        """
        Unregister a service.
        
        Args:
            service_type: Type or name of the service
        """
        async with self._lock:
            self._services.pop(service_type, None)
            self._factories.pop(service_type, None)
            self._singletons.pop(service_type, None)
            logger.debug(f"Unregistered service: {service_type}")
    
    async def clear(self) -> None:
        """Clear all registered services"""
        async with self._lock:
            self._services.clear()
            self._factories.clear()
            self._singletons.clear()
            logger.info("Service container cleared")
    
    def get_registered_services(self) -> List[str]:
        """Get list of all registered service types"""
        return list(set(self._services.keys()) | set(self._factories.keys()))


# Global service container instance
service_container = ServiceContainer()
