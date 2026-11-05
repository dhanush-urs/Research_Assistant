"""
Research OS Core Platform

This module provides the foundational infrastructure for the Research Operating System,
including plugin systems, registries, event bus, service container, configuration,
workflow engine, permissions, and health monitoring.
"""

from .plugin import (
    Plugin,
    PluginStatus,
    Permission,
    PluginConfig,
    PluginMetadata,
    PluginHealth,
    PluginError,
    PluginInitializationError,
    PluginExecutionError,
    PluginValidationError,
    PluginDependencyError,
    PluginPermissionError
)

from .agent_plugin import (
    AgentPlugin,
    AgentInput,
    AgentOutput,
    AgentCheckpoint
)

from .tool_plugin import (
    ToolPlugin,
    ToolInput,
    ToolOutput,
    ToolCapability
)

from .model_plugin import (
    ModelPlugin,
    ModelInput,
    ModelOutput,
    ModelMessage,
    ModelCapability
)

from .event_bus import EventBus, Event, event_bus

from .service_container import (
    ServiceContainer,
    ServiceNotFoundError,
    service_container
)

from .config import (
    Settings,
    Environment,
    settings,
    load_config_from_file,
    save_config_to_file
)

from .plugin_registry import PluginRegistry

from .agent_registry import AgentRegistry

from .tool_registry import ToolRegistry

from .model_registry import ModelRegistry

from .workflow_engine import (
    WorkflowEngine,
    WorkflowDefinition,
    WorkflowNode,
    WorkflowExecution,
    NodeStatus
)

from .permissions import (
    PermissionManager,
    PermissionContext,
    PermissionResult,
    permission_manager
)

from .health_monitor import (
    HealthMonitor,
    SystemHealth,
    ComponentHealth,
    HealthCheckResult
)

__all__ = [
    # Plugin interfaces
    "Plugin",
    "PluginStatus",
    "Permission",
    "PluginConfig",
    "PluginMetadata",
    "PluginHealth",
    "PluginError",
    "PluginInitializationError",
    "PluginExecutionError",
    "PluginValidationError",
    "PluginDependencyError",
    "PluginPermissionError",
    
    # Agent plugin
    "AgentPlugin",
    "AgentInput",
    "AgentOutput",
    "AgentCheckpoint",
    
    # Tool plugin
    "ToolPlugin",
    "ToolInput",
    "ToolOutput",
    "ToolCapability",
    
    # Model plugin
    "ModelPlugin",
    "ModelInput",
    "ModelOutput",
    "ModelMessage",
    "ModelCapability",
    
    # Event bus
    "EventBus",
    "Event",
    "event_bus",
    
    # Service container
    "ServiceContainer",
    "ServiceNotFoundError",
    "service_container",
    
    # Configuration
    "Settings",
    "Environment",
    "settings",
    "load_config_from_file",
    "save_config_to_file",
    
    # Registries
    "PluginRegistry",
    "AgentRegistry",
    "ToolRegistry",
    "ModelRegistry",
    
    # Workflow engine
    "WorkflowEngine",
    "WorkflowDefinition",
    "WorkflowNode",
    "WorkflowExecution",
    "NodeStatus",
    
    # Permissions
    "PermissionManager",
    "PermissionContext",
    "PermissionResult",
    "permission_manager",
    
    # Health monitoring
    "HealthMonitor",
    "SystemHealth",
    "ComponentHealth",
    "HealthCheckResult",
]
