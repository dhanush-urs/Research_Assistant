import asyncio
import time
from tavily import AsyncTavilyClient
from config import settings
from models.schemas import SearchOutput, Source, MapperOutput, PlannerOutput
from utils.retries import with_retries

BAD_DOMAINS = ["youtube.com", "linkedin.com", "github.com", "aws.amazon.com", "ibm.com", "swagger.io", "vimeo.com", "facebook.com", "twitter.com", "instagram.com"]

async def run_search(mapper_output: MapperOutput, planner_output: PlannerOutput, emit_cb) -> SearchOutput:
    start_time = time.time()
    try:
        client = AsyncTavilyClient(api_key=settings.tavily_api_key)
        
        all_sources = []
        seen_urls = set()
        filtered_count = 0
        
        # Limit to top 15 queries to avoid explosion of sources
        max_results_per_query = 5
        queries = [mapper_output.topic] + mapper_output.subtopics + planner_output.tasks
        if len(queries) > 15:
            queries = queries[:15]
            
        emit_cb("info", f"Searching across {len(queries)} queries...", "log")
        
        async def fetch(q):
            async def _do_fetch():
                res = await client.search(q, search_depth="basic", max_results=max_results_per_query)
                return res.get("results", [])
            try:
                return await with_retries(_do_fetch, max_retries=3, base_delay=1)
            except Exception:
                return []
                
        # Batching queries to avoid hitting rate limits all at once
        batch_size = 5
        for i in range(0, len(queries), batch_size):
            batch_queries = queries[i:i+batch_size]
            results_list = await asyncio.gather(*(fetch(q) for q in batch_queries))
            
            for results in results_list:
                for r in results:
                    url = r.get("url", "")
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        if any(domain in url.lower() for domain in BAD_DOMAINS):
                            filtered_count += 1
                            continue
                            
                        all_sources.append(Source(
                            title=r.get("title", "Untitled"),
                            url=url,
                            snippet=r.get("content", "")
                        ))
            emit_cb("running", f"Found {len(all_sources)} sources...", "progress", metrics={"sources_found": len(all_sources)})
            
            if i + batch_size < len(queries):
                await asyncio.sleep(1) # Pacing
                
        elapsed = int(time.time() - start_time)
        return SearchOutput(
            sources=all_sources, 
            filtered_count=filtered_count,
            duration=elapsed
        )
    except Exception as e:
        raise Exception("Search provider unavailable") from e
