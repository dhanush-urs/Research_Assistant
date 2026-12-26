"""
Search Agent Plugin for Research OS.

Supports modular search combining:
- Tavily web search (when TAVILY_API_KEY is configured and non-dummy)
- Official free academic connectors (arXiv, OpenAlex, Crossref, Semantic Scholar, PubMed)

Includes URL normalization, domain-suffix filtering, DOI/URL deduplication,
and bounded query concurrency.
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from tavily import AsyncTavilyClient

from config import settings
from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from models.schemas import MapperOutput, PlannerOutput, SearchOutput, Source
from services.academic_search import normalize_url, run_academic_search
from services.free_web_search import run_free_web_search
from utils.retries import with_retries

logger = logging.getLogger(__name__)

BAD_DOMAINS = [
    "medium.com", "dev.to", "reddit.com", "quora.com",
    "towardsdatascience.com", "substack.com", "hackernoon.com",
    "youtube.com", "linkedin.com", "vimeo.com",
    "facebook.com", "twitter.com", "x.com", "instagram.com",
    "template.net", "venngage.com", "fiveable.me", "aidocmaker.com",
]

PREFERRED_DOMAINS = [
    "arxiv.org", "semanticscholar.org", "doi.org", "nature.com",
    "ieee.org", "acm.org", ".edu", ".gov", ".mil",
    "springer.com", "nih.gov", "research.google",
    "anthropic.com", "openai.com", "microsoft.com",
]


def _extract_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _is_bad_domain(url: str) -> bool:
    domain = _extract_domain(url)
    if not domain:
        return True
    return any(domain == bd or domain.endswith("." + bd) for bd in BAD_DOMAINS)


def _has_real_tavily_key() -> bool:
    key = (settings.tavily_api_key or "").strip()
    return bool(key) and "dummy" not in key.lower()


def calculate_credibility(url: str) -> float:
    """Calculate heuristic domain credibility score for a URL."""
    url_lower = (url or "").lower()
    domain = _extract_domain(url_lower)

    tier1_domains = [
        "ieee.org", "acm.org", "springer.com", "nature.com", "arxiv.org",
        "sciencedirect.com", "nih.gov", "pubmed.ncbi.nlm.nih.gov", "doi.org",
        "openai.com", "anthropic.com", "research.google", "deepmind.com",
        "semanticscholar.org", "openalex.org",
    ]
    tier2_domains = ["stanford.edu", "mit.edu", "berkeley.edu"]
    tier3_domains = ["huggingface.co", "langchain.com", "engineering.fb.com", "nvidia.com", "microsoft.com"]
    tier4_domains = ["forbes.com", "techcrunch.com", "wired.com", "theverge.com", "venturebeat.com", "zdnet.com"]

    if any(domain == d or domain.endswith("." + d) for d in tier1_domains) or domain.endswith((".gov", ".mil")):
        return 1.0
    if domain.endswith(".edu") or any(d in domain for d in tier2_domains):
        return 0.85
    if any(domain == d or domain.endswith("." + d) for d in tier3_domains):
        return 0.70
    if any(domain == d or domain.endswith("." + d) for d in tier4_domains):
        return 0.40
    return 0.25


class SearchAgent(AgentPlugin):
    """Search agent plugin using Tavily web search and/or academic connectors."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._client: Optional[AsyncTavilyClient] = None
        self._fallback_output: Optional[SearchOutput] = None
        self._emit_callback: Optional[Callable] = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Search",
            version="2.1.0",
            description="Modular search agent combining web search and academic paper connectors",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS, Permission.API_CALL],
            capabilities={
                "web_search": True,
                "free_web_search": True,
                "academic_search": True,
                "connectors": ["tavily", "wikipedia", "hn_algolia", "ddg_instant", "arxiv", "openalex", "crossref", "semantic_scholar", "pubmed"],
                "credibility_scoring": True,
                "domain_filtering": True,
                "url_normalization": True,
            },
            tags=["search", "web", "academic", "sources"],
        )

    async def initialize(self) -> None:
        if _has_real_tavily_key():
            self._client = AsyncTavilyClient(api_key=settings.tavily_api_key)
        else:
            self._client = None
            logger.info("TAVILY_API_KEY not configured — SearchAgent will use free web + academic connectors")
        self._fallback_output = SearchOutput(sources=[], filtered_count=0, duration=0)
        self._update_status(PluginStatus.IDLE)

    async def shutdown(self) -> None:
        if self._client is not None and hasattr(self._client, "close"):
            try:
                res = self._client.close()
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:
                logger.warning(f"Error closing Tavily client: {exc}")
        self._client = None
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
        return self._client is not None or bool(settings.enable_academic_search)

    async def capabilities(self) -> Dict[str, Any]:
        return {
            "web_search": self._client is not None,
            "academic_search": bool(settings.enable_academic_search),
            "credibility_scoring": True,
            "domain_filtering": True,
            "max_parallel_queries": 12,
            "max_results_per_query": 5,
        }

    async def dependencies(self) -> list:
        return []

    def set_emit_callback(self, callback: Callable) -> None:
        self._emit_callback = callback

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        mapper_raw = input_data.context.get("mapper")
        planner_raw = input_data.context.get("planner")
        subtopics = mapper_raw.get("subtopics", []) if isinstance(mapper_raw, dict) else getattr(mapper_raw, "subtopics", [])
        tasks = planner_raw.get("tasks", []) if isinstance(planner_raw, dict) else getattr(planner_raw, "tasks", [])
        query_count = len(subtopics or []) + len(tasks or []) + 1
        return {
            "strategy": "hybrid_web_and_academic_search",
            "estimated_duration": 60,
            "query_count": min(max(query_count, 1), 12),
            "requires_tavily": self._client is not None,
            "academic_connectors_enabled": bool(settings.enable_academic_search),
        }

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = time.time()
        try:
            mapper_raw = input_data.context.get("mapper")
            planner_raw = input_data.context.get("planner")

            if isinstance(mapper_raw, dict) and mapper_raw:
                mapper_output = MapperOutput(**mapper_raw)
            elif isinstance(mapper_raw, MapperOutput):
                mapper_output = mapper_raw
            else:
                mapper_output = MapperOutput(topic=input_data.query, subtopics=[input_data.query])

            if isinstance(planner_raw, dict) and planner_raw:
                planner_output = PlannerOutput(**planner_raw)
            elif isinstance(planner_raw, PlannerOutput):
                planner_output = planner_raw
            else:
                planner_output = PlannerOutput(research_goal=input_data.query, tasks=[])

            result = await run_search(
                mapper_output,
                planner_output,
                self._emit_callback or (lambda *args, **kwargs: None),
                tavily_client=self._client,
            )

            elapsed = int(time.time() - start_time)
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "sources_found": len(result.sources),
                    "filtered_count": result.filtered_count,
                    "tavily_enabled": self._client is not None,
                    "academic_enabled": bool(settings.enable_academic_search),
                },
            )
        except Exception as exc:
            self._record_error(str(exc))
            elapsed = int(time.time() - start_time)
            return AgentOutput(
                result=self._fallback_output.model_dump(),
                status="error",
                duration_seconds=elapsed,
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


async def run_search(
    mapper_output: MapperOutput,
    planner_output: PlannerOutput,
    emit_cb: Callable,
    tavily_client: Optional[AsyncTavilyClient] = None,
) -> SearchOutput:
    """Execute web search (if Tavily configured) and/or academic connectors with deduplication."""
    start_time = time.time()
    all_sources: List[Source] = []
    seen_urls: set[str] = set()
    seen_dois: set[str] = set()
    filtered_count = 0

    main_topic = (mapper_output.topic or planner_output.research_goal or "").strip()
    if not main_topic:
        return SearchOutput(sources=[], filtered_count=0, duration=0)

    # Deduplicate search queries while anchoring to the main topic
    queries: List[str] = [main_topic]
    seen_q: set[str] = {main_topic.lower()}
    for item in list(mapper_output.subtopics) + list(planner_output.tasks):
        text = (item or "").strip()
        if not text:
            continue
        q = text if main_topic.lower() in text.lower() else f"{main_topic} {text}"
        q_key = q.lower()
        if q_key not in seen_q:
            seen_q.add(q_key)
            queries.append(q)
        if len(queries) >= 10:
            break

    # 1. General web search via Tavily (optional; free web fallback always available)
    active_tavily = tavily_client
    if active_tavily is None and _has_real_tavily_key():
        active_tavily = AsyncTavilyClient(api_key=settings.tavily_api_key)

    tavily_added = 0
    if active_tavily is not None:
        emit_cb("info", f"Searching web via Tavily across {len(queries)} queries...", "log")
        sem = asyncio.Semaphore(4)

        async def fetch_tavily(q: str):
            async with sem:
                async def _do_fetch():
                    res = await active_tavily.search(q, search_depth="basic", max_results=5)
                    return res.get("results", [])
                try:
                    return await with_retries(_do_fetch, max_retries=2, base_delay=1)
                except Exception as exc:
                    emit_cb("warning", f"Web search query failed: {str(exc)[:100]}", "log")
                    return []

        results_list = await asyncio.gather(*(fetch_tavily(q) for q in queries))
        for results in results_list:
            for r in results:
                raw_url = (r.get("url") or "").strip()
                norm = normalize_url(raw_url)
                if not norm or norm in seen_urls:
                    continue
                seen_urls.add(norm)
                if _is_bad_domain(raw_url):
                    filtered_count += 1
                    continue
                all_sources.append(Source(
                    title=(r.get("title") or "Untitled").strip(),
                    url=raw_url,
                    snippet=(r.get("content") or "").strip()[:1500],
                    credibility_score=calculate_credibility(raw_url),
                    domain=_extract_domain(raw_url),
                    source_connector="tavily",
                ))
                tavily_added += 1
    else:
        emit_cb("info", "Tavily API key not configured; using free web search + academic connectors.", "log")

    # 1b. Free unauthenticated general web search (runs whenever Tavily is absent, fails, or returns sparse results)
    if active_tavily is None or tavily_added < 4:
        free_queries = queries[:2]
        emit_cb("info", f"Querying free web connectors (Wikipedia, HN Algolia, DDG Instant) across {len(free_queries)} queries...", "log")
        for fq in free_queries:
            try:
                web_sources, wstats = await run_free_web_search(fq, max_results_per_connector=4, max_concurrency=3)
                emit_cb("info", f"Free web connector stats: {wstats['per_connector_counts']}", "log")
                for src in web_sources:
                    norm = normalize_url(src.url)
                    if not norm or norm in seen_urls:
                        continue
                    seen_urls.add(norm)
                    if _is_bad_domain(src.url):
                        filtered_count += 1
                        continue
                    # Preserve connector credibility if higher than default heuristic
                    heuristic = calculate_credibility(src.url)
                    src.credibility_score = max(heuristic, src.credibility_score or 0.0)
                    all_sources.append(src)
            except Exception as exc:
                emit_cb("warning", f"Free web search error: {type(exc).__name__}: {str(exc)[:100]}", "log")

    # 2. Modular academic paper search (arXiv, OpenAlex, Crossref, Semantic Scholar, PubMed)
    if settings.enable_academic_search:
        academic_queries = queries[:3]  # Anchor main topic + top 2 subtopics for precision & politeness
        emit_cb("info", f"Querying academic connectors across {len(academic_queries)} focused queries...", "log")
        for aq in academic_queries:
            try:
                acad_sources, stats = await run_academic_search(aq, max_results_per_connector=5, max_concurrency=3)
                emit_cb("info", f"Academic connector stats: {stats['per_connector_counts']}", "log")
                for src in acad_sources:
                    norm = normalize_url(src.url)
                    doi_key = src.doi.strip().lower() if src.doi else None
                    if not norm or norm in seen_urls or (doi_key and doi_key in seen_dois):
                        continue
                    seen_urls.add(norm)
                    if doi_key:
                        seen_dois.add(doi_key)
                    all_sources.append(src)
            except Exception as exc:
                emit_cb("warning", f"Academic search error: {type(exc).__name__}: {str(exc)[:100]}", "log")

    # Rank sources by credibility score descending while keeping diversity
    all_sources.sort(key=lambda s: (-(s.credibility_score or 0.0), s.title.lower()))
    elapsed = int(time.time() - start_time)
    emit_cb(
        "running",
        f"Found {len(all_sources)} unique credible sources ({filtered_count} filtered)...",
        "progress",
        metrics={"sources_found": len(all_sources)},
    )
    return SearchOutput(sources=all_sources, filtered_count=filtered_count, duration=elapsed)
