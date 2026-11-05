"""
Agent plugin interface for Research OS.

Agents extend the base Plugin interface with agent-specific
methods for planning, execution, and checkpointing.
"""

from abc import abstractmethod
from typing import Dict, Any, Optional, List
from pydantic import BaseModel
from datetime import datetime

from .plugin import Plugin, PluginConfig, PluginStatus


class AgentInput(BaseModel):
    """Input for agent execution"""
    query: str
    context: Dict[str, Any] = {}
    session_id: Optional[str] = None
    project_id: Optional[str] = None


class AgentOutput(BaseModel):
    """Output from agent execution"""
    result: Dict[str, Any]
    status: str
    duration_seconds: float
    tokens_used: int = 0
    metadata: Dict[str, Any] = {}


class AgentCheckpoint(BaseModel):
    """Checkpoint for agent execution"""
    agent_id: str
    session_id: str
    timestamp: datetime
    state: Dict[str, Any]
    progress: float
    status: PluginStatus


class AgentPlugin(Plugin):
    """
    Base interface for agent plugins.
    
    Agents are autonomous components that can plan, execute, and
    resume complex research tasks.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._checkpoint: Optional[AgentCheckpoint] = None
    
    @property
    def plugin_type(self) -> str:
        return "agent"
    
    @abstractmethod
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """
        Plan execution strategy for the given input.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            Dict with plan information including steps, estimates, etc.
        """
        pass
    
    @abstractmethod
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """
        Execute the agent's primary function.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            AgentOutput with results and metadata
        """
        pass
    
    @abstractmethod
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """
        Resume execution from a checkpoint.
        
        Args:
            checkpoint: Previous execution checkpoint
            
        Returns:
            AgentOutput with resumed execution results
        """
        pass
    
    @abstractmethod
    async def cancel(self) -> None:
        """
        Cancel ongoing execution.
        
        Should gracefully stop any running operations and clean up.
        """
        pass
    
    @abstractmethod
    async def checkpoint(self) -> AgentCheckpoint:
        """
        Create a checkpoint of current execution state.
        
        Returns:
            AgentCheckpoint with current state
        """
        pass
    
    def _save_checkpoint(self, checkpoint: AgentCheckpoint) -> None:
        """Save checkpoint internally"""
        self._checkpoint = checkpoint
    
    def _load_checkpoint(self) -> Optional[AgentCheckpoint]:
        """Load saved checkpoint"""
        return self._checkpoint
