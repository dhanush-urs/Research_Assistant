from tavily import AsyncTavilyClient
from config import settings
from models.schemas import SearchOutput, Source, PlannerOutput

async def run_search(planner_output: PlannerOutput) -> SearchOutput:
    try:
        client = AsyncTavilyClient(api_key=settings.tavily_api_key)
        query = planner_output.research_goal
        
        response = await client.search(query, search_depth="basic", max_results=20)
        
        sources = []
        for result in response.get("results", []):
            sources.append(Source(
                title=result.get("title", "Untitled"),
                url=result.get("url", ""),
                snippet=result.get("content", "")
            ))
            
        return SearchOutput(sources=sources)
    except Exception as e:
        raise Exception("Search provider unavailable") from e
