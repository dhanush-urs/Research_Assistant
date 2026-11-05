"""
Planner Agent Plugin for Research OS.

Migrated from the original planner.py to use the AgentPlugin interface.
"""

import json
from typing import Dict, Any, Optional
from datetime import datetime

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import PlannerOutput
from config import settings
from utils.parser import safe_parse_json
from utils.retries import with_retries
from llm import get_llm
from langchain_core.messages import HumanMessage


class PlannerAgent(AgentPlugin):
    """
    Planner agent plugin for Research OS.
    
    Breaks down user queries into research goals and actionable tasks.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
    
    async def metadata(self) -> PluginMetadata:
        """Return planner agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Planner",
            version="2.0.0",
            description="Research planning agent that breaks down queries into goals and tasks",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "research_planning": True,
                "comparison_detection": True,
                "task_breakdown": True
            },
            tags=["planning", "research"]
        )
    
    async def initialize(self) -> None:
        """Initialize the planner agent"""
        self._llm = get_llm("PLANNER", temperature=0.3)
        
        # Create fallback output
        self._fallback_output = PlannerOutput(
            research_goal="",
            tasks=[
                "Research topic",
                "Collect sources",
                "Extract evidence",
                "Generate report"
            ]
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the planner agent"""
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check planner agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate planner agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return planner agent capabilities"""
        return {
            "research_planning": True,
            "comparison_detection": True,
            "task_breakdown": True,
            "supported_models": ["PLANNER"]
        }
    
    async def dependencies(self) -> list:
        """Return planner agent dependencies"""
        return []
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """
        Plan execution strategy for the given input.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            Dict with plan information
        """
        query = input_data.query
        
        # Determine if this is a comparison query
        comparison_keywords = ["vs", "versus", "compared to", "better than", "worse than"]
        is_comparison = any(keyword in query.lower() for keyword in comparison_keywords)
        
        return {
            "strategy": "llm_generation",
            "is_comparison_query": is_comparison,
            "estimated_duration": 30,
            "requires_search": True,
            "requires_extraction": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """
        Execute the planner agent's primary function.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            AgentOutput with planning results
        """
        start_time = datetime.utcnow()
        
        try:
            # Call the original run_planner logic
            result = await run_planner(input_data.query)
            
            duration = (datetime.utcnow() - start_time).total_seconds()
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=duration,
                tokens_used=0,  # Would need actual tracking
                metadata={
                    "is_comparison_query": result.is_comparison_query
                }
            )
            
        except Exception as e:
            self._record_error(str(e))
            raise  # Bubble up the exception to the workflow orchestrator for structured failure handling
    
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """
        Resume execution from a checkpoint.
        
        Args:
            checkpoint: Previous execution checkpoint
            
        Returns:
            AgentOutput with resumed execution results
        """
        # For planner, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """
        Cancel ongoing execution.
        
        Planner is stateless, so cancel is a no-op.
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
            state={},  # Planner is stateless
            progress=1.0,
            status=self._status
        )


async def run_planner(query: str) -> PlannerOutput:
    """
    Original run_planner function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    # Attempt 1: Normal generation (try structured output first if supported)
    prompt_normal = f"""You are a senior research planner. Given a user query, break it down into a concrete research goal and exactly 5 actionable research tasks.
Determine if the user query asks to compare two or more technologies, concepts, or entities (e.g., 'RAG vs Long Context', 'React vs Vue'). If so, set is_comparison_query to true.
User Query: {query}

Output valid JSON ONLY matching this schema:
{{
    "research_goal": "string",
    "tasks": ["string", "string", "string", "string", "string"],
    "is_comparison_query": boolean
}}"""

    # Attempt 2: Strict JSON instruction
    prompt_strict = f"""You are a senior research planner. Given a user query, break it down into a concrete research goal and exactly 5 actionable research tasks.
Determine if the user query asks to compare two or more technologies, concepts, or entities. If so, set is_comparison_query to true.
User Query: {query}

CRITICAL: Return ONLY raw, valid JSON. No markdown, no explanations, no trailing commas.
{{
    "research_goal": "string",
    "tasks": ["string", "string", "string", "string", "string"],
    "is_comparison_query": boolean
}}"""

    # Attempt 3: Compact schema
    prompt_compact = f"""Plan research for: {query}
Determine if it is a comparison query. Return ONLY valid JSON:
{{"research_goal":"...","tasks":["...","...","...","...","..."],"is_comparison_query":true}}"""

    prompts = [prompt_normal, prompt_strict, prompt_compact]
    
    llm = get_llm("PLANNER", temperature=0.3)
    
    # Try structured output first if the provider supports it
    structured_llm = None
    try:
        if hasattr(llm, "with_structured_output"):
            structured_llm = llm.with_structured_output(PlannerOutput)
    except Exception:
        pass

    for attempt, prompt_text in enumerate(prompts, 1):
        try:
            if structured_llm and attempt == 1:
                # Try structured output on first attempt
                res = await structured_llm.ainvoke([HumanMessage(content=prompt_text)])
                if isinstance(res, PlannerOutput):
                    return res
                # if it returned a dict instead
                if isinstance(res, dict):
                    return PlannerOutput(**res)
        except Exception:
            pass # Fall back to string parsing
            
        try:
            async def fetch_plan():
                response = await llm.ainvoke([HumanMessage(content=prompt_text)])
                return response.content

            content = await with_retries(fetch_plan, max_retries=1, base_delay=1)
            data = safe_parse_json(content)
            return PlannerOutput(**data)
        except Exception as e:
            if attempt == 3:
                print(f"Planner failed after 3 attempts: {e}")
                raise  # Raise the final exception so the workflow can handle it gracefully
            continue

    # Fallback if the prompts list was somehow empty
    raise RuntimeError("Planner failed to execute any prompts.")
