import asyncio
import time
from tavily import AsyncTavilyClient
from config import settings
from models.schemas import SearchOutput, Source, MapperOutput, PlannerOutput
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

async def run_search(mapper_output: MapperOutput, planner_output: PlannerOutput, emit_cb) -> SearchOutput:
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
            except Exception:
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
