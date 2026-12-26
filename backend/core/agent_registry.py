"""
Agent Registry for Research OS.

Manages agent plugins with agent-specific lifecycle and execution.
"""

import asyncio
from typing import Dict, List, Optional, Any
from datetime import datetime, timezone
import logging

from .plugin_registry import PluginRegistry
from .agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint
from .event_bus import EventBus
from .plugin import PluginStatus

logger = logging.getLogger(__name__)


class AgentRegistry(PluginRegistry):
    """
    Registry for agent plugins.
    
    Extends the base PluginRegistry with agent-specific functionality
    including execution management, checkpointing, and status tracking.
    """
    
    def __init__(self, event_bus: EventBus):
        super().__init__(event_bus)
        self.active_executions: Dict[str, Dict[str, Any]] = {}
        self.execution_history: List[Dict[str, Any]] = []
        self._execution_counter = 0
        
        # Subscribe to agent-specific events
        self.event_bus.subscribe("agent_started", self._on_agent_started)
        self.event_bus.subscribe("agent_completed", self._on_agent_completed)
        self.event_bus.subscribe("agent_failed", self._on_agent_failed)
    
    async def register_agent(
        self,
        agent: AgentPlugin,
        config: Optional[Any] = None
    ) -> None:
        """
        Register an agent plugin.
        
        Args:
            agent: AgentPlugin instance
            config: Optional agent configuration
        """
        await self.register(agent, config)
        logger.info(f"Registered agent: {agent.plugin_id}")
    
    async def execute_agent(
        self,
        agent_id: str,
        input_data: AgentInput,
        execution_id: Optional[str] = None
    ) -> AgentOutput:
        """
        Execute an agent.
        
        Args:
            agent_id: ID of agent to execute
            input_data: Input data for agent
            execution_id: Optional execution ID for tracking
            
        Returns:
            AgentOutput with execution results
            
        Raises:
            ValueError: If agent not found
        """
        agent = await self.get_plugin(agent_id)
        if not agent:
            raise ValueError(f"Agent {agent_id} not found")
        
        if not isinstance(agent, AgentPlugin):
            raise ValueError(f"Plugin {agent_id} is not an agent")
        
        # Generate execution ID if not provided
        if execution_id is None:
            execution_id = f"exec_{self._execution_counter}"
            self._execution_counter += 1
        
        # Track execution
        self.active_executions[execution_id] = {
            "agent_id": agent_id,
            "input_data": input_data.model_dump(),
            "started_at": datetime.now(timezone.utc),
            "status": "running"
        }
        
        # Emit start event
        await self.event_bus.emit(
            "agent_started",
            {
                "agent_id": agent_id,
                "execution_id": execution_id,
                "input": input_data.model_dump()
            },
            source="agent_registry"
        )
        
        try:
            # Execute agent
            start_time = datetime.now(timezone.utc)
            output = await agent.execute(input_data)
            duration = (datetime.now(timezone.utc) - start_time).total_seconds()
            
            # Update execution tracking
            self.active_executions[execution_id].update({
                "status": "completed",
                "completed_at": datetime.now(timezone.utc),
                "duration_seconds": duration,
                "output": output.model_dump()
            })
            
            # Add to history
            self.execution_history.append(self.active_executions[execution_id].copy())
            
            # Emit completion event
            await self.event_bus.emit(
                "agent_completed",
                {
                    "agent_id": agent_id,
                    "execution_id": execution_id,
                    "output": output.model_dump(),
                    "duration_seconds": duration
                },
                source="agent_registry"
            )
            
            logger.info(f"Agent {agent_id} completed in {duration:.2f}s")
            return output
            
        except Exception as e:
            # Update execution tracking
            self.active_executions[execution_id].update({
                "status": "failed",
                "failed_at": datetime.now(timezone.utc),
                "error": str(e)
            })
            
            # Emit failure event
            await self.event_bus.emit(
                "agent_failed",
                {
                    "agent_id": agent_id,
                    "execution_id": execution_id,
                    "error": str(e)
                },
                source="agent_registry"
            )
            
            logger.error(f"Agent {agent_id} failed: {e}")
            raise
    
    async def resume_agent(
        self,
        agent_id: str,
        checkpoint: AgentCheckpoint,
        execution_id: Optional[str] = None
    ) -> AgentOutput:
        """
        Resume an agent from a checkpoint.
        
        Args:
            agent_id: ID of agent to resume
            checkpoint: Checkpoint to resume from
            execution_id: Optional execution ID for tracking
            
        Returns:
            AgentOutput with resumed execution results
        """
        agent = await self.get_plugin(agent_id)
        if not agent:
            raise ValueError(f"Agent {agent_id} not found")
        
        if not isinstance(agent, AgentPlugin):
            raise ValueError(f"Plugin {agent_id} is not an agent")
        
        # Generate execution ID if not provided
        if execution_id is None:
            execution_id = f"exec_{self._execution_counter}"
            self._execution_counter += 1
        
        # Track execution
        self.active_executions[execution_id] = {
            "agent_id": agent_id,
            "checkpoint": checkpoint.model_dump(),
            "started_at": datetime.now(timezone.utc),
            "status": "resuming"
        }
        
        # Emit resume event
        await self.event_bus.emit(
            "agent_resumed",
            {
                "agent_id": agent_id,
                "execution_id": execution_id,
                "checkpoint": checkpoint.model_dump()
            },
            source="agent_registry"
        )
        
        try:
            # Resume agent
            start_time = datetime.now(timezone.utc)
            output = await agent.resume(checkpoint)
            duration = (datetime.now(timezone.utc) - start_time).total_seconds()
            
            # Update execution tracking
            self.active_executions[execution_id].update({
                "status": "completed",
                "completed_at": datetime.now(timezone.utc),
                "duration_seconds": duration,
                "output": output.model_dump()
            })
            
            # Add to history
            self.execution_history.append(self.active_executions[execution_id].copy())
            
            logger.info(f"Agent {agent_id} resumed and completed in {duration:.2f}s")
            return output
            
        except Exception as e:
            # Update execution tracking
            self.active_executions[execution_id].update({
                "status": "failed",
                "failed_at": datetime.now(timezone.utc),
                "error": str(e)
            })
            
            logger.error(f"Agent {agent_id} resume failed: {e}")
            raise
    
    async def cancel_agent(self, agent_id: str, execution_id: str) -> None:
        """
        Cancel an ongoing agent execution.
        
        Args:
            agent_id: ID of agent to cancel
            execution_id: Execution ID to cancel
        """
        execution = self.active_executions.get(execution_id)
        if not execution:
            raise ValueError(f"Execution {execution_id} not found")
        
        if execution["agent_id"] != agent_id:
            raise ValueError(f"Execution {execution_id} belongs to different agent")
        
        agent = await self.get_plugin(agent_id)
        if not agent:
            raise ValueError(f"Agent {agent_id} not found")
        
        if not isinstance(agent, AgentPlugin):
            raise ValueError(f"Plugin {agent_id} is not an agent")
        
        # Cancel agent
        await agent.cancel()
        
        # Update execution tracking
        execution.update({
            "status": "cancelled",
            "cancelled_at": datetime.now(timezone.utc)
        })
        
        # Emit cancel event
        await self.event_bus.emit(
            "agent_cancelled",
            {
                "agent_id": agent_id,
                "execution_id": execution_id
            },
            source="agent_registry"
        )
        
        logger.info(f"Agent {agent_id} execution {execution_id} cancelled")
    
    async def create_checkpoint(
        self,
        agent_id: str,
        execution_id: str
    ) -> AgentCheckpoint:
        """
        Create a checkpoint for an agent execution.
        
        Args:
            agent_id: ID of agent
            execution_id: Execution ID
            
        Returns:
            AgentCheckpoint with current state
        """
        agent = await self.get_plugin(agent_id)
        if not agent:
            raise ValueError(f"Agent {agent_id} not found")
        
        if not isinstance(agent, AgentPlugin):
            raise ValueError(f"Plugin {agent_id} is not an agent")
        
        checkpoint = await agent.checkpoint()
        logger.info(f"Created checkpoint for agent {agent_id}")
        return checkpoint
    
    async def get_execution_status(
        self,
        execution_id: str
    ) -> Optional[Dict[str, Any]]:
        """
        Get status of an execution.
        
        Args:
            execution_id: Execution ID
            
        Returns:
            Execution status or None
        """
        return self.active_executions.get(execution_id)
    
    async def get_execution_history(
        self,
        agent_id: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Get execution history.
        
        Args:
            agent_id: Filter by agent ID
            limit: Maximum number of executions to return
            
        Returns:
            List of execution records
        """
        history = self.execution_history
        
        if agent_id:
            history = [e for e in history if e["agent_id"] == agent_id]
        
        return history[-limit:]
    
    async def get_agent_stats(self, agent_id: str) -> Dict[str, Any]:
        """
        Get statistics for an agent.
        
        Args:
            agent_id: ID of agent
            
        Returns:
            Agent statistics
        """
        executions = await self.get_execution_history(agent_id, limit=1000)
        
        if not executions:
            return {
                "agent_id": agent_id,
                "total_executions": 0,
                "successful_executions": 0,
                "failed_executions": 0,
                "average_duration_seconds": 0.0
            }
        
        successful = len([e for e in executions if e["status"] == "completed"])
        failed = len([e for e in executions if e["status"] == "failed"])
        
        durations = [
            e.get("duration_seconds", 0)
            for e in executions
            if e.get("duration_seconds")
        ]
        avg_duration = sum(durations) / len(durations) if durations else 0.0
        
        return {
            "agent_id": agent_id,
            "total_executions": len(executions),
            "successful_executions": successful,
            "failed_executions": failed,
            "average_duration_seconds": avg_duration,
            "success_rate": successful / len(executions) if executions else 0.0
        }
    
    async def _on_agent_started(self, event) -> None:
        """Handle agent started event"""
        logger.debug(f"Agent started: {event.data.get('agent_id')}")
    
    async def _on_agent_completed(self, event) -> None:
        """Handle agent completed event"""
        logger.debug(f"Agent completed: {event.data.get('agent_id')}")
    
    async def _on_agent_failed(self, event) -> None:
        """Handle agent failed event"""
        logger.error(f"Agent failed: {event.data.get('agent_id')} - {event.data.get('error')}")
