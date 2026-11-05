"""
Workflow Engine for Research OS.

Provides dynamic workflow construction and execution with pluggable nodes.
"""

import asyncio
from typing import Dict, List, Optional, Any, Callable
from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field
import logging

from .event_bus import EventBus, Event
from .agent_registry import AgentRegistry, AgentPlugin, AgentInput
from .plugin import PluginStatus

logger = logging.getLogger(__name__)


class NodeStatus(Enum):
    """Status of a workflow node"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class WorkflowNode(BaseModel):
    """Definition of a workflow node"""
    node_id: str
    agent_id: str
    name: str
    description: str
    input_mapping: Dict[str, str] = Field(default_factory=dict)
    output_mapping: Dict[str, str] = Field(default_factory=dict)
    dependencies: List[str] = Field(default_factory=list)
    timeout_seconds: int = 300
    retry_count: int = 3
    enabled: bool = True
    metadata: Dict[str, Any] = Field(default_factory=dict)


class WorkflowExecution(BaseModel):
    """Execution state of a workflow"""
    workflow_id: str
    workflow_name: str
    started_at: datetime
    status: NodeStatus
    nodes: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    context: Dict[str, Any] = Field(default_factory=dict)
    current_node: Optional[str] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class WorkflowDefinition(BaseModel):
    """Definition of a workflow"""
    workflow_id: str
    name: str
    description: str
    nodes: List[WorkflowNode]
    start_node: str
    end_nodes: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class WorkflowEngine:
    """
    Dynamic workflow engine for Research OS.
    
    Workflows are defined as DAGs of nodes that execute agents.
    Nodes can be dynamically registered and workflows can be constructed
    programmatically or through configuration.
    """
    
    def __init__(self, agent_registry: AgentRegistry, event_bus: EventBus):
        self.agent_registry = agent_registry
        self.event_bus = event_bus
        self.workflows: Dict[str, WorkflowDefinition] = {}
        self.executions: Dict[str, WorkflowExecution] = {}
        self._execution_counter = 0
        
        # Subscribe to workflow events
        self.event_bus.subscribe("workflow_started", self._on_workflow_started)
        self.event_bus.subscribe("workflow_completed", self._on_workflow_completed)
        self.event_bus.subscribe("workflow_failed", self._on_workflow_failed)
        self.event_bus.subscribe("node_started", self._on_node_started)
        self.event_bus.subscribe("node_completed", self._on_node_completed)
        self.event_bus.subscribe("node_failed", self._on_node_failed)
    
    async def register_workflow(self, workflow: WorkflowDefinition) -> None:
        """
        Register a workflow definition.
        
        Args:
            workflow: WorkflowDefinition to register
        """
        self.workflows[workflow.workflow_id] = workflow
        
        # Validate workflow
        await self._validate_workflow(workflow)
        
        logger.info(f"Registered workflow: {workflow.workflow_id} ({workflow.name})")
    
    async def _validate_workflow(self, workflow: WorkflowDefinition) -> None:
        """Validate a workflow definition"""
        # Check start node exists
        if workflow.start_node not in [n.node_id for n in workflow.nodes]:
            raise ValueError(f"Start node {workflow.start_node} not found in workflow")
        
        # Check end nodes exist
        for end_node in workflow.end_nodes:
            if end_node not in [n.node_id for n in workflow.nodes]:
                raise ValueError(f"End node {end_node} not found in workflow")
        
        # Check all dependencies exist
        node_ids = {n.node_id for n in workflow.nodes}
        for node in workflow.nodes:
            for dep in node.dependencies:
                if dep not in node_ids:
                    raise ValueError(f"Node {node.node_id} depends on non-existent node {dep}")
        
        # Check for cycles
        if await self._has_cycle(workflow):
            raise ValueError("Workflow contains cycles")
    
    async def _has_cycle(self, workflow: WorkflowDefinition) -> bool:
        """Check if workflow has cycles using DFS"""
        node_ids = {n.node_id for n in workflow.nodes}
        adjacency = {node_id: [] for node_id in node_ids}
        
        for node in workflow.nodes:
            adjacency[node.node_id] = node.dependencies
        
        visited = set()
        recursion_stack = set()
        
        def dfs(node_id: str) -> bool:
            visited.add(node_id)
            recursion_stack.add(node_id)
            
            for neighbor in adjacency[node_id]:
                if neighbor not in visited:
                    if dfs(neighbor):
                        return True
                elif neighbor in recursion_stack:
                    return True
            
            recursion_stack.remove(node_id)
            return False
        
        for node_id in node_ids:
            if node_id not in visited:
                if dfs(node_id):
                    return True
        
        return False
    
    async def execute_workflow(
        self,
        workflow_id: str,
        initial_context: Dict[str, Any],
        execution_id: Optional[str] = None
    ) -> WorkflowExecution:
        """
        Execute a workflow.
        
        Args:
            workflow_id: ID of workflow to execute
            initial_context: Initial context for the workflow
            execution_id: Optional execution ID for tracking
            
        Returns:
            WorkflowExecution with execution results
            
        Raises:
            ValueError: If workflow not found
        """
        workflow = self.workflows.get(workflow_id)
        if not workflow:
            raise ValueError(f"Workflow {workflow_id} not found")
        
        # Generate execution ID if not provided
        if execution_id is None:
            execution_id = f"workflow_exec_{self._execution_counter}"
            self._execution_counter += 1
        
        # Create execution state
        execution = WorkflowExecution(
            workflow_id=workflow_id,
            workflow_name=workflow.name,
            started_at=datetime.utcnow(),
            status=NodeStatus.RUNNING,
            context=initial_context.copy(),
            current_node=workflow.start_node
        )
        
        self.executions[execution_id] = execution
        
        # Emit start event
        await self.event_bus.emit(
            "workflow_started",
            {
                "workflow_id": workflow_id,
                "execution_id": execution_id,
                "context": initial_context
            },
            source="workflow_engine"
        )
        
        try:
            # Execute workflow
            await self._execute_workflow_dag(workflow, execution)
            
            # Mark as completed
            execution.status = NodeStatus.COMPLETED
            execution.completed_at = datetime.utcnow()
            execution.current_node = None
            
            # Emit completion event
            await self.event_bus.emit(
                "workflow_completed",
                {
                    "workflow_id": workflow_id,
                    "execution_id": execution_id,
                    "context": execution.context,
                    "duration_seconds": (execution.completed_at - execution.started_at).total_seconds()
                },
                source="workflow_engine"
            )
            
            logger.info(f"Workflow {workflow_id} completed successfully")
            return execution
            
        except Exception as e:
            # Mark as failed
            execution.status = NodeStatus.FAILED
            execution.error = str(e)
            execution.current_node = None
            
            # Emit failure event
            await self.event_bus.emit(
                "workflow_failed",
                {
                    "workflow_id": workflow_id,
                    "execution_id": execution_id,
                    "error": str(e)
                },
                source="workflow_engine"
            )
            
            logger.error(f"Workflow {workflow_id} failed: {e}")
            raise
    
    async def _execute_workflow_dag(
        self,
        workflow: WorkflowDefinition,
        execution: WorkflowExecution
    ) -> None:
        """Execute workflow as DAG"""
        # Build node map
        node_map = {node.node_id: node for node in workflow.nodes}
        
        # Track completed nodes
        completed = set()
        
        # Execute nodes in dependency order
        while len(completed) < len(workflow.nodes):
            # Find nodes whose dependencies are satisfied
            ready_nodes = []
            for node in workflow.nodes:
                if node.node_id in completed:
                    continue
                if not node.enabled:
                    completed.add(node.node_id)
                    execution.nodes[node.node_id] = {
                        "status": NodeStatus.SKIPPED.value,
                        "skipped_reason": "disabled"
                    }
                    continue
                if all(dep in completed for dep in node.dependencies):
                    ready_nodes.append(node)
            
            if not ready_nodes:
                raise RuntimeError("No ready nodes - possible cycle or unsatisfied dependencies")
            
            # Execute ready nodes in parallel
            tasks = [
                self._execute_node(node, execution, node_map)
                for node in ready_nodes
            ]
            
            await asyncio.gather(*tasks)
            
            # Mark nodes as completed
            for node in ready_nodes:
                completed.add(node.node_id)
    
    async def _execute_node(
        self,
        node: WorkflowNode,
        execution: WorkflowExecution,
        node_map: Dict[str, WorkflowNode]
    ) -> None:
        """Execute a single workflow node"""
        execution.current_node = node.node_id
        execution.nodes[node.node_id] = {
            "status": NodeStatus.RUNNING.value,
            "started_at": datetime.utcnow().isoformat()
        }
        
        # Emit node start event
        await self.event_bus.emit(
            "node_started",
            {
                "workflow_id": execution.workflow_id,
                "node_id": node.node_id,
                "agent_id": node.agent_id
            },
            source="workflow_engine"
        )
        
        try:
            # Prepare input from context
            input_data = self._prepare_node_input(node, execution.context)
            
            # Execute agent
            agent = await self.agent_registry.get_plugin(node.agent_id)
            if not agent:
                raise ValueError(f"Agent {node.agent_id} not found")
            
            output = await self.agent_registry.execute_agent(
                node.agent_id,
                input_data
            )
            
            # Update context with output
            self._update_context_from_output(node, output, execution.context)
            
            # Mark node as completed
            execution.nodes[node.node_id].update({
                "status": NodeStatus.COMPLETED.value,
                "completed_at": datetime.utcnow().isoformat(),
                "output": output.model_dump()
            })
            
            # Emit node completion event
            await self.event_bus.emit(
                "node_completed",
                {
                    "workflow_id": execution.workflow_id,
                    "node_id": node.node_id,
                    "agent_id": node.agent_id
                },
                source="workflow_engine"
            )
            
            logger.debug(f"Node {node.node_id} completed")
            
        except Exception as e:
            # Mark node as failed
            execution.nodes[node.node_id].update({
                "status": NodeStatus.FAILED.value,
                "failed_at": datetime.utcnow().isoformat(),
                "error": str(e)
            })
            
            # Emit node failure event
            await self.event_bus.emit(
                "node_failed",
                {
                    "workflow_id": execution.workflow_id,
                    "node_id": node.node_id,
                    "agent_id": node.agent_id,
                    "error": str(e)
                },
                source="workflow_engine"
            )
            
            logger.error(f"Node {node.node_id} failed: {e}")
            raise
    
    def _prepare_node_input(
        self,
        node: WorkflowNode,
        context: Dict[str, Any]
    ) -> AgentInput:
        """Prepare agent input from workflow context"""
        # Map context keys to agent input fields
        input_data = {}
        
        for context_key, input_field in node.input_mapping.items():
            if context_key in context:
                input_data[input_field] = context[context_key]
        
        # Add entire context if no mapping specified
        if not node.input_mapping:
            input_data = context.copy()
        
        return AgentInput(**input_data)
    
    def _update_context_from_output(
        self,
        node: WorkflowNode,
        output: Any,
        context: Dict[str, Any]
    ) -> None:
        """Update workflow context from agent output"""
        # Map output fields to context keys
        output_dict = output.model_dump() if hasattr(output, 'model_dump') else output
        
        for output_field, context_key in node.output_mapping.items():
            if output_field in output_dict:
                context[context_key] = output_dict[output_field]
        
        # Add entire output if no mapping specified
        if not node.output_mapping:
            context.update(output_dict)
    
    async def cancel_workflow(self, execution_id: str) -> None:
        """
        Cancel a workflow execution.
        
        Args:
            execution_id: Execution ID to cancel
        """
        execution = self.executions.get(execution_id)
        if not execution:
            raise ValueError(f"Execution {execution_id} not found")
        
        execution.status = NodeStatus.CANCELLED
        
        # Cancel current node if any
        if execution.current_node:
            try:
                await self.agent_registry.cancel_agent(
                    execution.current_node,
                    execution_id
                )
            except Exception as e:
                logger.error(f"Error cancelling node {execution.current_node}: {e}")
        
        # Emit cancel event
        await self.event_bus.emit(
            "workflow_cancelled",
            {
                "execution_id": execution_id
            },
            source="workflow_engine"
        )
        
        logger.info(f"Workflow execution {execution_id} cancelled")
    
    async def get_execution_status(
        self,
        execution_id: str
    ) -> Optional[WorkflowExecution]:
        """
        Get status of a workflow execution.
        
        Args:
            execution_id: Execution ID
            
        Returns:
            WorkflowExecution or None
        """
        return self.executions.get(execution_id)
    
    async def get_workflow_definition(
        self,
        workflow_id: str
    ) -> Optional[WorkflowDefinition]:
        """
        Get a workflow definition.
        
        Args:
            workflow_id: Workflow ID
            
        Returns:
            WorkflowDefinition or None
        """
        return self.workflows.get(workflow_id)
    
    async def list_workflows(self) -> List[Dict[str, Any]]:
        """List all registered workflows"""
        return [
            {
                "workflow_id": wf.workflow_id,
                "name": wf.name,
                "description": wf.description,
                "node_count": len(wf.nodes)
            }
            for wf in self.workflows.values()
        ]
    
    async def _on_workflow_started(self, event) -> None:
        """Handle workflow started event"""
        logger.debug(f"Workflow started: {event.data.get('workflow_id')}")
    
    async def _on_workflow_completed(self, event) -> None:
        """Handle workflow completed event"""
        logger.info(f"Workflow completed: {event.data.get('workflow_id')}")
    
    async def _on_workflow_failed(self, event) -> None:
        """Handle workflow failed event"""
        logger.error(f"Workflow failed: {event.data.get('workflow_id')} - {event.data.get('error')}")
    
    async def _on_node_started(self, event) -> None:
        """Handle node started event"""
        logger.debug(f"Node started: {event.data.get('node_id')}")
    
    async def _on_node_completed(self, event) -> None:
        """Handle node completed event"""
        logger.debug(f"Node completed: {event.data.get('node_id')}")
    
    async def _on_node_failed(self, event) -> None:
        """Handle node failed event"""
        logger.error(f"Node failed: {event.data.get('node_id')} - {event.data.get('error')}")
