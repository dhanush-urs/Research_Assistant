"""
Mapper Agent Plugin for Research OS.
"""

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict

from langchain_core.messages import HumanMessage

from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from llm import get_llm
from models.schemas import IntentOutput, MapperOutput
from utils.parser import safe_parse_json


class MapperAgent(AgentPlugin):
    """Breaks down resolved topics into deduplicated subtopics."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Research Mapper",
            version="2.1.0",
            description="Research mapper agent that breaks down topics into subtopics",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "topic_breakdown": True,
                "subtopic_generation": True,
                "research_scope_analysis": True,
            },
            tags=["mapping", "research", "planning"],
        )

    async def initialize(self) -> None:
        self._llm = get_llm("LIGHTWEIGHT", temperature=0.2)
        self._fallback_output = MapperOutput(topic="", subtopics=[])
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
            "topic_breakdown": True,
            "subtopic_generation": True,
            "max_subtopics": 10,
            "min_subtopics": 3,
        }

    async def dependencies(self) -> list:
        return []

    def set_emit_callback(self, callback: Callable) -> None:
        self._emit_callback = callback

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        intent_raw = input_data.context.get("intent") or {}
        scale = intent_raw.get("scale", "medium") if isinstance(intent_raw, dict) else getattr(intent_raw, "scale", "medium")
        subtopic_count = {"small": 3, "medium": 5, "large": 7, "research": 8}.get(scale, 5)
        return {"strategy": "llm_generation", "estimated_duration": 15, "subtopic_count": subtopic_count}

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = datetime.now(timezone.utc)
        try:
            intent_raw = input_data.context.get("intent")
            if isinstance(intent_raw, dict) and intent_raw:
                intent_output = IntentOutput(**intent_raw)
            elif isinstance(intent_raw, IntentOutput):
                intent_output = intent_raw
            else:
                intent_output = IntentOutput(
                    user_query=input_data.query,
                    resolved_topic=input_data.query,
                    domain="general",
                    aliases=[],
                    scale="medium",
                )

            result = await run_mapper(intent_output, self._emit_callback or (lambda *args, **kwargs: None))
            duration = (datetime.now(timezone.utc) - start_time).total_seconds()
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=duration,
                tokens_used=0,
                metadata={"subtopic_count": len(result.subtopics)},
            )
        except Exception as exc:
            self._record_error(str(exc))
            duration = (datetime.now(timezone.utc) - start_time).total_seconds()
            fallback = MapperOutput(topic=input_data.query, subtopics=[input_data.query])
            return AgentOutput(
                result=fallback.model_dump(),
                status="error",
                duration_seconds=duration,
                tokens_used=0,
                metadata={"fallback": True, "error": str(exc)},
            )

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


async def run_mapper(intent_output: IntentOutput, emit_cb: Callable) -> MapperOutput:
    emit_cb("info", "Mapping research subtopics...", "log")
    prompt = (
        "You are a research scope mapper. Generate 5-7 distinct, non-redundant subtopics covering the topic, "
        "including opposing perspectives or limitations where relevant.\n"
        f"Resolved Topic: {intent_output.resolved_topic}\n"
        f"Domain: {intent_output.domain}\n"
        f"Scale: {intent_output.scale}\n\n"
        "Output valid JSON ONLY:\n"
        f'{{"topic": "{intent_output.resolved_topic}", "subtopics": ["string", "string", "string", "string", "string"]}}'
    )
    llm = get_llm("LIGHTWEIGHT", temperature=0.2)
    response = await asyncio.wait_for(llm.ainvoke([HumanMessage(content=prompt)]), timeout=60.0)
    data = safe_parse_json(response.content)
    if not isinstance(data, dict):
        raise ValueError("Mapper returned non-object JSON")

    seen = set()
    deduped = []
    for sub in data.get("subtopics", []):
        s = str(sub).strip()
        key = s.lower()
        if s and key not in seen:
            seen.add(key)
            deduped.append(s)
    if not deduped:
        deduped = [intent_output.resolved_topic]

    result = MapperOutput(topic=str(data.get("topic") or intent_output.resolved_topic).strip(), subtopics=deduped[:8])
    emit_cb("info", f"Generated {len(result.subtopics)} subtopics", "log")
    return result
