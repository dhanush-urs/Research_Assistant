"""
Tool Registry for Research OS.

Manages tool plugins with tool-specific execution and capability management.
"""

import asyncio
from typing import Dict, List, Optional, Any
from datetime import datetime
import logging

from .plugin_registry import PluginRegistry
from .tool_plugin import ToolPlugin, ToolInput, ToolOutput, ToolCapability
from .event_bus import EventBus
from .plugin import PluginStatus

logger = logging.getLogger(__name__)


class ToolRegistry(PluginRegistry):
    """
    Registry for tool plugins.
    
    Extends the base PluginRegistry with tool-specific functionality
    including capability management and execution tracking.
    """
    
    def __init__(self, event_bus: EventBus):
        super().__init__(event_bus)
        self.tool_capabilities: Dict[str, Dict[str, ToolCapability]] = {}
        self.execution_stats: Dict[str, Dict[str, Any]] = {}
        self._execution_counter = 0
        
        # Subscribe to tool-specific events
        self.event_bus.subscribe("tool_executed", self._on_tool_executed)
        self.event_bus.subscribe("tool_failed", self._on_tool_failed)
    
    async def register_tool(
        self,
        tool: ToolPlugin,
        config: Optional[Any] = None
    ) -> None:
        """
        Register a tool plugin.
        
        Args:
            tool: ToolPlugin instance
            config: Optional tool configuration
        """
        await self.register(tool, config)
        
        # Register capabilities
        capabilities = await tool.register_capabilities()
        self.tool_capabilities[tool.plugin_id] = capabilities
        
        # Initialize stats
        self.execution_stats[tool.plugin_id] = {
            "total_executions": 0,
            "successful_executions": 0,
            "failed_executions": 0,
            "total_duration_seconds": 0.0
        }
        
        logger.info(f"Registered tool: {tool.plugin_id} with {len(capabilities)} capabilities")
    
    async def execute_tool(
        self,
        tool_id: str,
        input_data: ToolInput,
        execution_id: Optional[str] = None
    ) -> ToolOutput:
        """
        Execute a tool.
        
        Args:
            tool_id: ID of tool to execute
            input_data: Input data for tool
            execution_id: Optional execution ID for tracking
            
        Returns:
            ToolOutput with execution results
            
        Raises:
            ValueError: If tool not found or operation not supported
        """
        tool = await self.get_plugin(tool_id)
        if not tool:
            raise ValueError(f"Tool {tool_id} not found")
        
        if not isinstance(tool, ToolPlugin):
            raise ValueError(f"Plugin {tool_id} is not a tool")
        
        # Check if tool supports the operation
        if not tool.has_capability(input_data.operation):
            raise ValueError(
                f"Tool {tool_id} does not support operation: {input_data.operation}"
            )
        
        # Check permissions
        capability = tool.get_capability(input_data.operation)
        if capability:
            # Permission checking would go here
            pass
        
        # Generate execution ID if not provided
        if execution_id is None:
            execution_id = f"tool_exec_{self._execution_counter}"
            self._execution_counter += 1
        
        # Update stats
        self.execution_stats[tool_id]["total_executions"] += 1
        
        # Emit start event
        await self.event_bus.emit(
            "tool_started",
            {
                "tool_id": tool_id,
                "execution_id": execution_id,
                "operation": input_data.operation
            },
            source="tool_registry"
        )
        
        try:
            # Execute tool
            start_time = datetime.utcnow()
            output = await tool.execute(input_data)
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            # Update stats
            self.execution_stats[tool_id]["successful_executions"] += 1
            self.execution_stats[tool_id]["total_duration_seconds"] += duration
            
            # Emit completion event
            await self.event_bus.emit(
                "tool_executed",
                {
                    "tool_id": tool_id,
                    "execution_id": execution_id,
                    "operation": input_data.operation,
                    "success": output.success,
                    "duration_seconds": duration
                },
                source="tool_registry"
            )
            
            logger.info(
                f"Tool {tool_id} executed {input_data.operation} "
                f"in {duration:.2f}s (success={output.success})"
            )
            return output
            
        except Exception as e:
            # Update stats
            self.execution_stats[tool_id]["failed_executions"] += 1
            
            # Emit failure event
            await self.event_bus.emit(
                "tool_failed",
                {
                    "tool_id": tool_id,
                    "execution_id": execution_id,
                    "operation": input_data.operation,
                    "error": str(e)
                },
                source="tool_registry"
            )
            
            logger.error(f"Tool {tool_id} failed: {e}")
            raise
    
    async def get_tool_capabilities(
        self,
        tool_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get tool capabilities.
        
        Args:
            tool_id: Optional tool ID to filter by
            
        Returns:
            Dict of capabilities
        """
        if tool_id:
            capabilities = self.tool_capabilities.get(tool_id, {})
            return {
                op: cap.model_dump()
                for op, cap in capabilities.items()
            }
        
        # Return all capabilities
        all_capabilities = {}
        for tool_id, capabilities in self.tool_capabilities.items():
            for op, cap in capabilities.items():
                all_capabilities[f"{tool_id}.{op}"] = cap.model_dump()
        
        return all_capabilities
    
    async def find_tools_for_operation(
        self,
        operation: str
    ) -> List[str]:
        """
        Find tools that support a specific operation.
        
        Args:
            operation: Operation to search for
            
        Returns:
            List of tool IDs that support the operation
        """
        matching_tools = []
        
        for tool_id, capabilities in self.tool_capabilities.items():
            if operation in capabilities:
                matching_tools.append(tool_id)
        
        return matching_tools
    
    async def get_tool_stats(self, tool_id: str) -> Dict[str, Any]:
        """
        Get statistics for a tool.
        
        Args:
            tool_id: ID of tool
            
        Returns:
            Tool statistics
        """
        stats = self.execution_stats.get(tool_id, {})
        
        if not stats:
            return {
                "tool_id": tool_id,
                "total_executions": 0,
                "successful_executions": 0,
                "failed_executions": 0,
                "average_duration_seconds": 0.0,
                "success_rate": 0.0
            }
        
        total = stats["total_executions"]
        avg_duration = (
            stats["total_duration_seconds"] / total
            if total > 0 else 0.0
        )
        
        return {
            "tool_id": tool_id,
            "total_executions": total,
            "successful_executions": stats["successful_executions"],
            "failed_executions": stats["failed_executions"],
            "average_duration_seconds": avg_duration,
            "success_rate": stats["successful_executions"] / total if total > 0 else 0.0
        }
    
    async def _on_tool_executed(self, event) -> None:
        """Handle tool executed event"""
        logger.debug(f"Tool executed: {event.data.get('tool_id')}")
    
    async def _on_tool_failed(self, event) -> None:
        """Handle tool failed event"""
        logger.error(f"Tool failed: {event.data.get('tool_id')} - {event.data.get('error')}")
