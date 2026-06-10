import asyncio
from tavily import AsyncTavilyClient
from config import settings
from models.schemas import SearchOutput, Source, MapperOutput

async def run_search(mapper_output: MapperOutput, emit_cb) -> SearchOutput:
    try:
        client = AsyncTavilyClient(api_key=settings.tavily_api_key)
        
        all_sources = []
        seen_urls = set()
        
        # We fetch 5 results per query.
        max_results_per_query = 5
        queries = [mapper_output.topic] + mapper_output.subtopics
        emit_cb("info", f"Searching across {len(queries)} queries...", "log")
        
        async def fetch(q):
            try:
                res = await client.search(q, search_depth="basic", max_results=max_results_per_query)
                return res.get("results", [])
            except Exception:
                return []
                
        # Batching queries to avoid hitting rate limits all at once
        batch_size = 10
        for i in range(0, len(queries), batch_size):
            batch_queries = queries[i:i+batch_size]
            results_list = await asyncio.gather(*(fetch(q) for q in batch_queries))
            
            for results in results_list:
                for r in results:
                    url = r.get("url", "")
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        all_sources.append(Source(
                            title=r.get("title", "Untitled"),
                            url=url,
                            snippet=r.get("content", "")
                        ))
            
            if i + batch_size < len(queries):
                await asyncio.sleep(1) # Pacing
                    
        return SearchOutput(sources=all_sources)
    except Exception as e:
        raise Exception("Search provider unavailable") from e
