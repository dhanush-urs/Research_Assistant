"""
Intent Resolver Agent Plugin for Research OS.
"""

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict

from langchain_core.messages import HumanMessage

from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from llm import get_llm
from models.schemas import IntentOutput
from utils.parser import safe_parse_json


class IntentResolverAgent(AgentPlugin):
    """Disambiguates research queries, identifies domains, aliases, and scale."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Intent Resolver",
            version="2.1.0",
            description="Intent resolution agent that disambiguates research queries and identifies domains",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "intent_resolution": True,
                "topic_disambiguation": True,
                "domain_identification": True,
                "scale_estimation": True,
            },
            tags=["intent", "resolution", "research"],
        )

    async def initialize(self) -> None:
        self._llm = get_llm("CLASSIFICATION", temperature=0.0)
        self._fallback_output = IntentOutput(
            user_query="", resolved_topic="", domain="general", aliases=[], scale="medium"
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
            "intent_resolution": True,
            "topic_disambiguation": True,
            "domain_identification": True,
            "scale_estimation": True,
        }

    async def dependencies(self) -> list:
        return []

    def set_emit_callback(self, callback: Callable) -> None:
        self._emit_callback = callback

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        word_count = len(input_data.query.split())
        return {
            "strategy": "llm_classification",
            "estimated_duration": 10,
            "complexity": "medium" if word_count > 10 else "simple",
        }

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = datetime.now(timezone.utc)
        try:
            result = await run_intent_resolver(
                input_data.query,
                self._emit_callback or (lambda *args, **kwargs: None),
            )
            duration = (datetime.now(timezone.utc) - start_time).total_seconds()
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=duration,
                tokens_used=0,
                metadata={
                    "resolved_topic": result.resolved_topic,
                    "domain": result.domain,
                    "scale": result.scale,
                },
            )
        except Exception as exc:
            self._record_error(str(exc))
            duration = (datetime.now(timezone.utc) - start_time).total_seconds()
            fallback = IntentOutput(
                user_query=input_data.query,
                resolved_topic=input_data.query,
                domain="general",
                aliases=[],
                scale="medium",
            )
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


async def run_intent_resolver(query: str, emit_cb: Callable) -> IntentOutput:
    emit_cb("info", f"Resolving intent for query: {query[:120]}", "log")
    prompt = (
        "You are a research topic disambiguator. Analyze the query while preserving its original intent.\n"
        f"Query: {query}\n\n"
        "Output valid JSON ONLY:\n"
        '{"user_query": "...", "resolved_topic": "...", "domain": "...", "aliases": ["..."], "scale": "small|medium|large|research"}'
    )
    llm = get_llm("CLASSIFICATION", temperature=0.0)
    response = await asyncio.wait_for(llm.ainvoke([HumanMessage(content=prompt)]), timeout=60.0)
    data = safe_parse_json(response.content)
    if not isinstance(data, dict):
        raise ValueError("Intent resolver returned non-object JSON")

    scale = str(data.get("scale", "medium")).lower()
    if scale not in ("small", "medium", "large", "research"):
        scale = "medium"

    aliases = data.get("aliases", [])
    if not isinstance(aliases, list):
        aliases = []

    result = IntentOutput(
        user_query=query,
        resolved_topic=str(data.get("resolved_topic") or query).strip(),
        domain=str(data.get("domain") or "general").strip(),
        aliases=[str(a).strip() for a in aliases if str(a).strip()],
        scale=scale,
    )
    emit_cb("info", f"Resolved Topic: {result.resolved_topic} (Domain: {result.domain}, Scale: {result.scale})", "log")
    return result
