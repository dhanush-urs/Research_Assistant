"""
Planner Agent Plugin for Research OS.
"""

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict

from langchain_core.messages import HumanMessage

from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from llm import get_llm
from models.schemas import PlannerOutput
from utils.parser import safe_parse_json


class PlannerAgent(AgentPlugin):
    """Breaks down research queries into structured goals and deduplicated tasks."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Planner",
            version="2.1.0",
            description="Research planning agent that breaks down queries into goals and tasks",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "research_planning": True,
                "comparison_detection": True,
                "task_breakdown": True,
            },
            tags=["planning", "research"],
        )

    async def initialize(self) -> None:
        self._llm = get_llm("PLANNER", temperature=0.2)
        self._fallback_output = PlannerOutput(
            research_goal="",
            tasks=["Search for relevant sources", "Extract evidence", "Verify claims", "Synthesize report"],
        )
        self._update_status(PluginStatus.IDLE)

    async def shutdown(self) -> None:
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)

    async def health_check(self) -> Any:
        from core.plugin import PluginHealth
        self._update_uptime()
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.now(timezone.utc),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0,
        )

    async def validate(self) -> bool:
        return self._llm is not None

    async def capabilities(self) -> Dict[str, Any]:
        return {
            "research_planning": True,
            "comparison_detection": True,
            "task_breakdown": True,
            "supported_models": ["PLANNER"],
        }

    async def dependencies(self) -> list:
        return []

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        query = input_data.query
        comparison_keywords = ["vs", "versus", "compare", "compared to", "better than", "worse than"]
        is_comparison = any(keyword in query.lower() for keyword in comparison_keywords)
        return {
            "strategy": "llm_generation",
            "is_comparison_query": is_comparison,
            "estimated_duration": 15,
            "requires_search": True,
            "requires_extraction": True,
        }

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = datetime.now(timezone.utc)
        try:
            result = await run_planner(input_data.query)
            duration = (datetime.now(timezone.utc) - start_time).total_seconds()
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=duration,
                tokens_used=0,
                metadata={"is_comparison_query": result.is_comparison_query},
            )
        except Exception as exc:
            self._record_error(str(exc))
            raise

    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {}),
        )
        return await self.execute(input_data)

    async def cancel(self) -> None:
        self._update_status(PluginStatus.CANCELLED)

    async def checkpoint(self) -> AgentCheckpoint:
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.now(timezone.utc),
            state={},
            progress=1.0,
            status=self._status,
        )


def _dedup_tasks(tasks: list) -> list[str]:
    seen = set()
    cleaned = []
    for t in tasks or []:
        s = str(t).strip()
        key = s.lower()
        if s and key not in seen:
            seen.add(key)
            cleaned.append(s)
    return cleaned


async def run_planner(query: str) -> PlannerOutput:
    cleaned_query = (query or "").strip()
    if len(cleaned_query) < 3:
        raise ValueError("Research query must be at least 3 characters long.")

    prompt = (
        "You are a senior research planner. Break the user query into a clear research goal "
        "and 5 distinct, actionable, non-duplicate research tasks. "
        "Set is_comparison_query=true if comparing two or more technologies, concepts, or entities.\n"
        f"User Query: {cleaned_query}\n\n"
        "Return valid JSON ONLY:\n"
        '{"research_goal": "string", "tasks": ["string", "string", "string", "string", "string"], "is_comparison_query": false}'
    )

    llm = get_llm("PLANNER", temperature=0.2)
    last_exc = None
    for attempt in range(2):
        try:
            response = await asyncio.wait_for(llm.ainvoke([HumanMessage(content=prompt)]), timeout=90.0)
            data = safe_parse_json(response.content)
            if not isinstance(data, dict):
                raise ValueError("Planner output is not a JSON object")
            tasks = _dedup_tasks(data.get("tasks", []))
            goal = str(data.get("research_goal") or cleaned_query).strip()
            is_comp = bool(data.get("is_comparison_query", False))
            if not tasks:
                raise ValueError("Planner produced zero tasks")
            return PlannerOutput(research_goal=goal, tasks=tasks[:7], is_comparison_query=is_comp)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                prompt = (
                    f"Plan research for: {cleaned_query}\n"
                    'Return ONLY raw valid JSON: {"research_goal":"...","tasks":["...","...","..."],"is_comparison_query":false}'
                )
    raise RuntimeError(f"Planner failed: {last_exc}") from last_exc
