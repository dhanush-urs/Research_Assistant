"""
Intent Resolver Agent Plugin for Research OS.

Migrated from the original intent_resolver.py to use the AgentPlugin interface.
"""

from typing import Dict, Any, Optional, Callable
from datetime import datetime

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import IntentOutput
from config import settings
from utils.parser import safe_parse_json
from utils.retries import with_retries
from llm import get_llm
from langchain_core.messages import HumanMessage


class IntentResolverAgent(AgentPlugin):
    """
    Intent resolver agent plugin for Research OS.
    
    Resolves user queries by disambiguating topics and identifying research domains.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return intent resolver agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Intent Resolver",
            version="2.0.0",
            description="Intent resolution agent that disambiguates research queries and identifies domains",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "intent_resolution": True,
                "topic_disambiguation": True,
                "domain_identification": True,
                "scale_estimation": True
            },
            tags=["intent", "resolution", "research"]
        )
    
    async def initialize(self) -> None:
        """Initialize the intent resolver agent"""
        self._llm = get_llm("REASONING", temperature=0.0)
        
        # Create fallback output
        self._fallback_output = IntentOutput(
            user_query="",
            resolved_topic="",
            domain="general",
            aliases=[],
            scale="medium"
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the intent resolver agent"""
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check intent resolver agent health"""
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
        """Validate intent resolver agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return intent resolver agent capabilities"""
        return {
            "intent_resolution": True,
            "topic_disambiguation": True,
            "domain_identification": True,
            "scale_estimation": True,
            "supported_domains": [
                "Computer Science",
                "Medicine",
                "History",
                "Physics",
                "Chemistry",
                "Biology",
                "Economics",
                "Psychology",
                "Sociology",
                "general"
            ]
        }
    
    async def dependencies(self) -> list:
        """Return intent resolver agent dependencies"""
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
        query = input_data.query
        
        # Analyze query complexity
        word_count = len(query.split())
        
        return {
            "strategy": "llm_generation",
            "estimated_duration": 20,
            "requires_context": word_count > 10,
            "complexity": "medium" if word_count > 10 else "simple"
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """
        Execute the intent resolver agent's primary function.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            AgentOutput with resolution results
        """
        start_time = datetime.utcnow()
        
        try:
            # Call the original run_intent_resolver logic
            result = await run_intent_resolver(
                input_data.query,
                self._emit_callback or (lambda *args, **kwargs: None)
            )
            
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=duration,
                tokens_used=0,
                metadata={
                    "resolved_topic": result.resolved_topic,
                    "domain": result.domain,
                    "scale": result.scale
                }
            )
            
        except Exception as e:
            self._record_error(str(e))
            
            # Return fallback output on failure
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            fallback = self._fallback_output.model_dump()
            fallback["user_query"] = input_data.query
            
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
        # For intent resolver, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """
        Cancel ongoing execution.
        
        Intent resolver is stateless, so cancel is a no-op.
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
            state={},  # Intent resolver is stateless
            progress=1.0,
            status=self._status
        )


async def run_intent_resolver(query: str, emit_cb: Callable) -> IntentOutput:
    """
    Original run_intent_resolver function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    emit_cb("info", f"Resolving intent for query: {query}", "log")
    
    prompt = f"""You are an expert research topic disambiguator.
Analyze the user's research query and resolve any ambiguity (e.g., acronyms, broad concepts).

Determine:
1. The exact 'resolved_topic'.
2. The 'domain' of research (e.g., Computer Science, Medicine, History).
3. Any common 'aliases' for the topic.
4. The 'scale' of the research topic:
   - "small": Highly specific, niche topic.
   - "medium": Standard topic.
   - "large": Broad, complex topic with many subfields.
   - "research": Extremely broad, covering entire disciplines.

Output valid JSON ONLY matching this schema:
{{
    "user_query": "{query}",
    "resolved_topic": "string",
    "domain": "string",
    "aliases": ["string"],
    "scale": "small" | "medium" | "large" | "research"
}}

Query: {query}
"""
    # OpenRouter's structured output compatibility varies, using JSON mode or raw output with parsing
    llm = get_llm("REASONING", temperature=0.0)
    
    async def fetch_intent():
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content
        
    content = await with_retries(fetch_intent, max_retries=3, base_delay=1)
    data = safe_parse_json(content)
    
    # Ensure 'user_query' is in the returned model (needs to be added to Schema too)
    data['user_query'] = query
    result = IntentOutput(**data)
    
    emit_cb("info", f"Resolved Topic: {result.resolved_topic} (Scale: {result.scale})", "log")
    return result
