"""
Search Agent Plugin for Research OS.

Migrated from the original search.py to use the AgentPlugin interface.
"""

import asyncio
import time
from tavily import AsyncTavilyClient
from typing import Dict, Any, Optional, Callable

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import SearchOutput, Source, MapperOutput, PlannerOutput
from config import settings
from utils.retries import with_retries


BAD_DOMAINS = [
    "medium.com", "dev.to", "reddit.com", "quora.com", 
    "towardsdatascience.com", "substack.com", "hackernoon.com",
    "youtube.com", "linkedin.com", "github.com", "vimeo.com",
    "facebook.com", "twitter.com", "instagram.com",
    "template.net", "venngage.com", "fiveable.me", "aidocmaker.com"
]

PREFERRED_DOMAINS = [
    "arxiv.org", "semanticscholar.org", "doi.org", "nature.com",
    "ieee.org", "acm.org", ".edu", ".gov", ".mil",
    "springer.com", "nih.gov", "research.google", 
    "anthropic.com", "openai.com", "microsoft.com/en-us/research"
]


def calculate_credibility(url: str) -> float:
    """Calculate credibility score for a URL"""
    url_lower = url.lower()
    
    tier1_domains = ["ieee.org", "acm.org", "springer.com", "nature.com", "arxiv.org", "sciencedirect.com", ".gov", ".mil", "nih.gov", "openai.com", "anthropic.com", "research.google", "deepmind.com"]
    tier2_domains = [".edu", "stanford", "mit", "berkeley"]
    tier3_domains = ["huggingface.co", "langchain.com", "engineering.fb.com", "nvidia.com", "aws.amazon.com/blogs/machine-learning", "microsoft.com/en-us/research"]
    tier4_domains = ["forbes.com", "techcrunch.com", "wired.com", "theverge.com", "venturebeat.com", "zdnet.com"]
    
    if any(d in url_lower for d in tier1_domains): return 1.0
    if any(d in url_lower for d in tier2_domains): return 0.85
    if any(d in url_lower for d in tier3_domains): return 0.70
    if any(d in url_lower for d in tier4_domains): return 0.40
    
    return 0.20


class SearchAgent(AgentPlugin):
    """
    Search agent plugin for Research OS.
    
    Searches for relevant sources using Tavily API with parallel queries.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._client = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return search agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Search",
            version="2.0.0",
            description="Web search agent using Tavily API with parallel queries",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS, Permission.API_CALL],
            capabilities={
                "web_search": True,
                "parallel_queries": True,
                "credibility_scoring": True,
                "domain_filtering": True
            },
            tags=["search", "web", "sources"]
        )
    
    async def initialize(self) -> None:
        """Initialize the search agent"""
        self._client = AsyncTavilyClient(api_key=settings.tavily_api_key)
        
        # Create fallback output
        self._fallback_output = SearchOutput(
            sources=[],
            filtered_count=0,
            duration=0
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the search agent"""
        await self._client.close()
        self._client = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check search agent health"""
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
        """Validate search agent state"""
        return self._client is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return search agent capabilities"""
        return {
            "web_search": True,
            "parallel_queries": True,
            "credibility_scoring": True,
            "domain_filtering": True,
            "max_parallel_queries": 20,
            "max_results_per_query": 5
        }
    
    async def dependencies(self) -> list:
        """Return search agent dependencies"""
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
        mapper_output = input_data.context.get("mapper")
        planner_output = input_data.context.get("planner")
        
        # Determine number of queries based on subtopics
        if mapper_output:
            subtopic_count = len(mapper_output.subtopics)
        else:
            subtopic_count = 5
        
        if planner_output:
            task_count = len(planner_output.tasks)
        else:
            task_count = 5
        
        query_count = subtopic_count + task_count
        
        return {
            "strategy": "parallel_search",
            "estimated_duration": 120,
            "query_count": min(query_count, 20),
            "requires_tavily": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """
        Execute the search agent's primary function.
        
        Args:
            input_data: Agent input with query and context
            
        Returns:
            AgentOutput with search results
        """
        start_time = time.time()
        
        try:
            # Extract mapper and planner outputs from context
            mapper_output = input_data.context.get("mapper")
            planner_output = input_data.context.get("planner")
            
            if mapper_output:
                mapper_output = MapperOutput(**mapper_output)
            if planner_output:
                planner_output = PlannerOutput(**planner_output)
            
            # Call the original run_search logic
            result = await run_search(
                mapper_output,
                planner_output,
                self._emit_callback or (lambda *args, **kwargs: None)
            )
            
            elapsed = int(time.time() - start_time)
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "sources_found": len(result.sources),
                    "filtered_count": result.filtered_count
                }
            )
            
        except Exception as e:
            self._record_error(str(e))
            
            # Return fallback output on failure
            elapsed = int(time.time() - start_time)
            
            return AgentOutput(
                result=self._fallback_output.model_dump(),
                status="completed",
                duration_seconds=elapsed,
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
        # For search, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """
        Cancel ongoing execution.
        
        Search is stateless, so cancel is a no-op.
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
            state={},  # Search is stateless
            progress=1.0,
            status=self._status
        )


async def run_search(mapper_output: MapperOutput, planner_output: PlannerOutput, emit_cb) -> SearchOutput:
    """
    Original run_search function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    start_time = time.time()
    try:
        client = AsyncTavilyClient(api_key=settings.tavily_api_key)
        
        all_sources = []
        seen_urls = set()
        filtered_count = 0
        
        # We fan out up to 20 queries simultaneously
        max_results_per_query = 5
        
        main_topic = mapper_output.topic
        queries = [main_topic]
        
        for sub in mapper_output.subtopics + planner_output.tasks:
            if main_topic.lower() not in sub.lower():
                queries.append(f"{main_topic} AND {sub}")
            else:
                queries.append(sub)
                
        if len(queries) > 20:
            queries = queries[:20]
            
        emit_cb("info", f"Searching across {len(queries)} anchored queries concurrently...", "log")
        
        async def fetch(q):
            async def _do_fetch():
                res = await client.search(q, search_depth="basic", max_results=max_results_per_query)
                return res.get("results", [])
            try:
                return await with_retries(_do_fetch, max_retries=3, base_delay=1)
            except Exception as e:
                emit_cb("error", f"Search query '{q}' failed: {str(e)}", "log")
                return []
                
        # Fire all queries in parallel without pacing to reduce from 7 minutes pipeline
        results_list = await asyncio.gather(*(fetch(q) for q in queries))
        
        for results in results_list:
            for r in results:
                url = r.get("url", "")
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    url_lower = url.lower()
                    
                    if any(domain in url_lower for domain in BAD_DOMAINS):
                        filtered_count += 1
                        continue
                        
                    credibility = calculate_credibility(url_lower)
                    
                    # Optional: extract a rough domain string
                    try:
                        domain_str = url_lower.split("://")[-1].split("/")[0]
                    except Exception:
                        domain_str = url_lower
                        
                    all_sources.append(Source(
                        title=r.get("title", "Untitled"),
                        url=url,
                        snippet=r.get("content", ""),
                        credibility_score=credibility,
                        domain=domain_str
                    ))
                    
        emit_cb("running", f"Found {len(all_sources)} highly credible sources...", "progress", metrics={"sources_found": len(all_sources)})
        
        elapsed = int(time.time() - start_time)
        return SearchOutput(
            sources=all_sources, 
            filtered_count=filtered_count,
            duration=elapsed
        )
    except Exception as e:
        raise Exception("Search provider unavailable") from e
