"""
Mapper Agent Plugin for Research OS.

Migrated from the original research_mapper.py to use the AgentPlugin interface.
"""

from typing import Dict, Any, Optional, Callable
from datetime import datetime

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import MapperOutput, IntentOutput
from config import settings
from utils.parser import safe_parse_json
from utils.retries import with_retries
from llm import get_llm
from langchain_core.messages import HumanMessage


class MapperAgent(AgentPlugin):
    """
    Mapper agent plugin for Research OS.
    
    Breaks down research topics into subtopics for comprehensive coverage.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return mapper agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Research Mapper",
            version="2.0.0",
            description="Research mapper agent that breaks down topics into subtopics",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "topic_breakdown": True,
                "subtopic_generation": True,
                "research_scope_analysis": True
            },
            tags=["mapping", "research", "planning"]
        )
    
    async def initialize(self) -> None:
        """Initialize the mapper agent"""
        self._llm = get_llm("REASONING", temperature=0.3)
        
        # Create fallback output
        self._fallback_output = MapperOutput(
            topic="",
            subtopics=[]
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the mapper agent"""
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check mapper agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self.status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate mapper agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return mapper agent capabilities"""
        return {
            "topic_breakdown": True,
            "subtopic_generation": True,
            "research_scope_analysis": True,
            "max_subtopics": 10,
            "min_subtopics": 3
        }
    
    async def dependencies(self) -> list:
        """Return mapper agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """
        Plan execution strategy for the given input.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            Dict with plan information
        """
        intent_output = input_data.context.get("intent")
        
        if intent_output:
            scale = intent_output.get("scale", "medium")
        else:
            scale = "medium"
        
        # Determine number of subtopics based on scale
        subtopic_count = {
            "small": 3,
            "medium": 5,
            "large": 8,
            "research": 10
        }.get(scale, 5)
        
        return {
            "strategy": "llm_generation",
            "estimated_duration": 25,
            "subtopic_count": subtopic_count,
            "requires_intent": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """
        Execute the mapper agent's primary function.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            AgentOutput with mapping results
        """
        start_time = datetime.utcnow()
        
        try:
            # Extract intent from context if available
            intent_output = input_data.context.get("intent")
            if intent_output:
                intent_output = IntentOutput(**intent_output)
            else:
                # If no intent in context, use query directly
                intent_output = IntentOutput(
                    user_query=input_data.query,
                    resolved_topic=input_data.query,
                    domain="general",
                    aliases=[],
                    scale="medium"
                )
            
            # Call the original run_mapper logic
            result = await run_mapper(
                intent_output,
                self._emit_callback or (lambda *args, **kwargs: None)
            )
            
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=duration,
                tokens_used=0,
                metadata={
                    "subtopic_count": len(result.subtopics)
                }
            )
            
        except Exception as e:
            self._record_error(str(e))
            
            # Return fallback output on failure
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            fallback = self._fallback_output.model_dump()
            fallback["topic"] = input_data.query
            
            return AgentOutput(
                result=fallback,
                status="completed",
                duration_seconds=duration,
                tokens_used=0,
                metadata={"fallback": True, "error": str(e)}
            )
    
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """
        Resume execution from a checkpoint.
        
        Args:
            checkpoint: Previous execution checkpoint
            
        Returns:
            AgentOutput with resumed execution results
        """
        # For mapper, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """
        Cancel ongoing execution.
        
        Mapper is stateless, so cancel is a no-op.
        """
        self._update_status(PluginStatus.CANCELLED)
    
    async def checkpoint(self) -> AgentCheckpoint:
        """
        Create a checkpoint of current execution state.
        
        Returns:
            AgentCheckpoint with current state
        """
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.utcnow(),
            state={},  # Mapper is stateless
            progress=1.0,
            status=self._status
        )


async def run_mapper(intent_output: IntentOutput, emit_cb: Callable) -> MapperOutput:
    """
    Original run_mapper function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    emit_cb("info", "Mapping research subtopics...", "log")
    
    prompt = f"""You are a research scope mapper. Given a resolved research topic, generate 5-7 specific subtopics that comprehensively cover the topic without being redundant.

Resolved Topic: {intent_output.resolved_topic}
Domain: {intent_output.domain}
Scale: {intent_output.scale}

Output valid JSON ONLY matching this schema:
{{
    "topic": "{intent_output.resolved_topic}",
    "subtopics": ["string", "string", "string", "string", "string"]
}}"""

    llm = get_llm("REASONING", temperature=0.3)

    async def fetch_subtopics():
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content

    content = await with_retries(fetch_subtopics, max_retries=3, base_delay=1)
    data = safe_parse_json(content)
    result = MapperOutput(**data)

    emit_cb("info", f"Generated {len(result.subtopics)} subtopics", "log")
    return result
