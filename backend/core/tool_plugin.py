"""
Tool plugin interface for Research OS.

Tools are independent, reusable components that perform specific
operations like web search, PDF parsing, database queries, etc.
"""

from abc import abstractmethod
from typing import Dict, Any, Optional, List
from pydantic import BaseModel, Field

from .plugin import Plugin, PluginConfig, Permission


class ToolInput(BaseModel):
    """Input for tool execution"""
    operation: str
    parameters: Dict[str, Any] = Field(default_factory=dict)
    context: Dict[str, Any] = Field(default_factory=dict)


class ToolOutput(BaseModel):
    """Output from tool execution"""
    success: bool
    result: Any
    error: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    duration_seconds: float = 0.0


class ToolCapability(BaseModel):
    """Capability description for a tool"""
    operation: str
    description: str
    parameters: Dict[str, Any] = Field(default_factory=dict)
    required_permissions: List[Permission] = Field(default_factory=list)
    returns: str = "any"


class ToolPlugin(Plugin):
    """
    Base interface for tool plugins.
    
    Tools are independent, stateless (or minimally stateful) components
    that perform specific operations. They can be used by agents or
    called directly through the tool registry.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._capabilities: Dict[str, ToolCapability] = {}
    
    @property
    def plugin_type(self) -> str:
        return "tool"
    
    @abstractmethod
    async def execute(self, input_data: ToolInput) -> ToolOutput:
        """
        Execute the tool's operation.
        
        Args:
            input_data: Tool input with operation and parameters
            
        Returns:
            ToolOutput with result or error
        """
        pass
    
    @abstractmethod
    async def register_capabilities(self) -> Dict[str, ToolCapability]:
        """
        Register the tool's capabilities.
        
        Returns:
            Dict mapping operation names to capability descriptions
        """
        pass
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return tool capabilities"""
        if not self._capabilities:
            self._capabilities = await self.register_capabilities()
        return {
            op: cap.model_dump() 
            for op, cap in self._capabilities.items()
        }
    
    def has_capability(self, operation: str) -> bool:
        """Check if tool supports an operation"""
        return operation in self._capabilities
    
    def get_capability(self, operation: str) -> Optional[ToolCapability]:
        """Get capability description for an operation"""
        return self._capabilities.get(operation)
