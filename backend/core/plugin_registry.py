"""
Plugin Registry for Research OS.

Manages plugin lifecycle, discovery, and dependency resolution.
"""

import asyncio
import importlib
import inspect
from pathlib import Path
from typing import Dict, List, Optional, Type, Any
from collections import defaultdict
import logging

from .plugin import (
    Plugin, PluginConfig, PluginStatus, PluginMetadata,
    PluginError, PluginDependencyError, PluginValidationError
)
from .event_bus import EventBus, Event
from .config import settings

logger = logging.getLogger(__name__)


class PluginRegistry:
    """
    Central registry for all plugins.
    
    Handles plugin discovery, registration, lifecycle management,
    dependency resolution, and health monitoring.
    """
    
    def __init__(self, event_bus: EventBus):
        self.event_bus = event_bus
        self.plugins: Dict[str, Plugin] = {}
        self.plugin_configs: Dict[str, PluginConfig] = {}
        self.plugin_metadata: Dict[str, PluginMetadata] = {}
        self.plugin_dependencies: Dict[str, List[str]] = defaultdict(list)
        self.dependents: Dict[str, List[str]] = defaultdict(list)
        self._lock = asyncio.Lock()
        
        # Subscribe to relevant events
        self.event_bus.subscribe("plugin_registered", self._on_plugin_registered)
        self.event_bus.subscribe("plugin_unregistered", self._on_plugin_unregistered)
        self.event_bus.subscribe("plugin_error", self._on_plugin_error)
    
    async def discover_plugins(self, plugin_directory: Optional[str] = None) -> List[str]:
        """
        Auto-discover plugins from filesystem.
        
        Args:
            plugin_directory: Directory to search for plugins
            
        Returns:
            List of discovered plugin module names
        """
        if plugin_directory is None:
            plugin_directory = settings.plugins.plugin_directory
        
        plugin_dir = Path(plugin_directory)
        discovered = []
        
        if not plugin_dir.exists():
            logger.warning(f"Plugin directory does not exist: {plugin_dir}")
            return discovered
        
        for py_file in plugin_dir.glob("*.py"):
            if py_file.name.startswith("_"):
                continue
            
            module_name = py_file.stem
            discovered.append(module_name)
            logger.debug(f"Discovered plugin module: {module_name}")
        
        logger.info(f"Discovered {len(discovered)} plugins in {plugin_dir}")
        return discovered
    
    async def register(
        self,
        plugin: Plugin,
        config: Optional[PluginConfig] = None
    ) -> None:
        """
        Register a plugin with the registry.
        
        Args:
            plugin: Plugin instance to register
            config: Optional plugin configuration
            
        Raises:
            PluginDependencyError: If dependencies are not satisfied
            PluginValidationError: If plugin validation fails
        """
        plugin_id = plugin.plugin_id
        
        if config is None:
            config = PluginConfig(
                plugin_id=plugin_id,
                plugin_type=plugin.plugin_type
            )
        
        async with self._lock:
            # Check if already registered
            if plugin_id in self.plugins:
                logger.warning(f"Plugin {plugin_id} already registered, skipping")
                return
            
            # Validate dependencies
            dependencies = await plugin.dependencies()
            for dep_id in dependencies:
                if dep_id not in self.plugins:
                    raise PluginDependencyError(
                        plugin_id,
                        f"Dependency not satisfied: {dep_id}"
                    )
            
            # Initialize plugin
            try:
                await plugin.initialize()
            except Exception as e:
                raise PluginError(plugin_id, f"Initialization failed: {str(e)}")
            
            # Validate plugin
            is_valid = await plugin.validate()
            if not is_valid:
                raise PluginValidationError(plugin_id, "Plugin validation failed")
            
            # Store plugin
            self.plugins[plugin_id] = plugin
            self.plugin_configs[plugin_id] = config
            self.plugin_dependencies[plugin_id] = dependencies
            
            # Update dependency graph
            for dep_id in dependencies:
                self.dependents[dep_id].append(plugin_id)
            
            # Get metadata
            metadata = await plugin.metadata()
            self.plugin_metadata[plugin_id] = metadata
            
            # Emit event
            await self.event_bus.emit(
                "plugin_registered",
                {
                    "plugin_id": plugin_id,
                    "plugin_type": plugin.plugin_type,
                    "metadata": metadata.model_dump()
                },
                source="plugin_registry"
            )
            
            logger.info(f"Registered plugin: {plugin_id} ({plugin.plugin_type})")
    
    async def unregister(self, plugin_id: str) -> None:
        """
        Unregister a plugin from the registry.
        
        Args:
            plugin_id: ID of plugin to unregister
        """
        async with self._lock:
            plugin = self.plugins.get(plugin_id)
            if not plugin:
                logger.warning(f"Plugin {plugin_id} not found, cannot unregister")
                return
            
            # Check if other plugins depend on this one
            dependents = self.dependents.get(plugin_id, [])
            if dependents:
                raise PluginDependencyError(
                    plugin_id,
                    f"Cannot unregister: depended on by {dependents}"
                )
            
            # Shutdown plugin
            try:
                await plugin.shutdown()
            except Exception as e:
                logger.error(f"Error shutting down plugin {plugin_id}: {e}")
            
            # Remove from registry
            del self.plugins[plugin_id]
            del self.plugin_configs[plugin_id]
            del self.plugin_metadata[plugin_id]
            
            # Update dependency graph
            for dep_id in self.plugin_dependencies[plugin_id]:
                self.dependents[dep_id].remove(plugin_id)
            del self.plugin_dependencies[plugin_id]
            
            # Emit event
            await self.event_bus.emit(
                "plugin_unregistered",
                {"plugin_id": plugin_id},
                source="plugin_registry"
            )
            
            logger.info(f"Unregistered plugin: {plugin_id}")
    
    async def get_plugin(self, plugin_id: str) -> Optional[Plugin]:
        """
        Get a plugin by ID.
        
        Args:
            plugin_id: ID of plugin to get
            
        Returns:
            Plugin instance or None
        """
        return self.plugins.get(plugin_id)
    
    async def get_plugin_config(self, plugin_id: str) -> Optional[PluginConfig]:
        """
        Get plugin configuration.
        
        Args:
            plugin_id: ID of plugin
            
        Returns:
            PluginConfig or None
        """
        return self.plugin_configs.get(plugin_id)
    
    async def get_plugin_metadata(self, plugin_id: str) -> Optional[PluginMetadata]:
        """
        Get plugin metadata.
        
        Args:
            plugin_id: ID of plugin
            
        Returns:
            PluginMetadata or None
        """
        return self.plugin_metadata.get(plugin_id)
    
    async def list_plugins(
        self,
        plugin_type: Optional[str] = None,
        status: Optional[PluginStatus] = None
    ) -> List[Dict[str, Any]]:
        """
        List all plugins, optionally filtered.
        
        Args:
            plugin_type: Filter by plugin type
            status: Filter by status
            
        Returns:
            List of plugin information
        """
        plugins = []
        
        for plugin_id, plugin in self.plugins.items():
            if plugin_type and plugin.plugin_type != plugin_type:
                continue
            
            if status and plugin.status != status:
                continue
            
            plugins.append({
                "plugin_id": plugin_id,
                "plugin_type": plugin.plugin_type,
                "status": plugin.status.value,
                "config": self.plugin_configs[plugin_id].model_dump(),
                "metadata": self.plugin_metadata[plugin_id].model_dump()
            })
        
        return plugins
    
    async def get_plugin_health(self, plugin_id: str) -> Optional[Dict[str, Any]]:
        """
        Get health status of a plugin.
        
        Args:
            plugin_id: ID of plugin
            
        Returns:
            Health information or None
        """
        plugin = await self.get_plugin(plugin_id)
        if not plugin:
            return None
        
        health = await plugin.health_check()
        return health.model_dump()
    
    async def check_all_health(self) -> Dict[str, Any]:
        """
        Check health of all registered plugins.
        
        Returns:
            Dict mapping plugin IDs to health status
        """
        health_report = {}
        
        for plugin_id in self.plugins:
            health = await self.get_plugin_health(plugin_id)
            if health:
                health_report[plugin_id] = health
        
        return health_report
    
    async def shutdown_all(self) -> None:
        """Shutdown all plugins in dependency order"""
        # Shutdown in reverse dependency order
        shutdown_order = sorted(
            self.plugins.keys(),
            key=lambda pid: len(self.plugin_dependencies[pid]),
            reverse=True
        )
        
        for plugin_id in shutdown_order:
            try:
                await self.unregister(plugin_id)
            except Exception as e:
                logger.error(f"Error shutting down plugin {plugin_id}: {e}")
        
        logger.info("All plugins shut down")
    
    async def _on_plugin_registered(self, event: Event) -> None:
        """Handle plugin registered event"""
        logger.debug(f"Plugin registered event: {event.data.get('plugin_id')}")
    
    async def _on_plugin_unregistered(self, event: Event) -> None:
        """Handle plugin unregistered event"""
        logger.debug(f"Plugin unregistered event: {event.data.get('plugin_id')}")
    
    async def _on_plugin_error(self, event: Event) -> None:
        """Handle plugin error event"""
        logger.error(f"Plugin error: {event.data}")
