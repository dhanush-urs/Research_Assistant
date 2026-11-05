import asyncio
from typing import List, Callable, Dict
import time
from urllib.parse import urlparse
from tavily import AsyncTavilyClient
from config import settings

# Bouncer Lists (Tier 1-4)
TIER_1_DOMAINS = ["arxiv.org", "nature.com", "science.org", "anthropic.com", "openai.com", "research.google", ".gov"]
TIER_2_DOMAINS = [".edu", "docs.aws.amazon.com", "reuters.com", "bloomberg.com", "stripe.com/docs"]
TIER_3_DOMAINS = ["martinfowler.com", "overreacted.io"]
TIER_4_DOMAINS = ["medium.com", "dev.to", "reddit.com", "quora.com", "hackernoon.com", "substack.com", "towardsdatascience.com"]

class BouncerAgent:
    @staticmethod
    def evaluate_source(url: str) -> Dict[str, any]:
        """Evaluates URL and returns Tier and Credibility Score (S_c). Returns None if auto-rejected."""
        domain = urlparse(url).netloc.lower()
        
        # Auto Reject Tier 4
        if any(bad in domain for bad in TIER_4_DOMAINS):
            return None
            
        tier = 3
        w_tier = 0.4
        
        if any(t1 in domain for t1 in TIER_1_DOMAINS):
            tier = 1
            w_tier = 1.0
        elif any(t2 in domain for t2 in TIER_2_DOMAINS):
            tier = 2
            w_tier = 0.8
            
        # Simplified S_c formula (omitting backlink/recency for speed)
        # S_c = W_tier * (0.6 * C_citation + 0.3 * D_recency + 0.1 * R_domain)
        # We will assume a baseline of 1.0 for the internal parameters here
        s_c = w_tier * 1.0 
        
        return {
            "url": url,
            "domain": domain,
            "tier": tier,
            "credibility_score": s_c
        }

class SearchSwarm:
    def __init__(self, emit_cb: Callable, scrape_queue: asyncio.Queue):
        self.emit_cb = emit_cb
        self.scrape_queue = scrape_queue
        self.client = AsyncTavilyClient(api_key=settings.tavily_api_key)
        
    async def fan_out_search(self, queries: List[str]):
        """Spawns 50+ parallel async queries."""
        self.emit_cb("info", f"Search Swarm deploying {len(queries)} concurrent queries...", "log")
        start_time = time.time()
        
        async def fetch(query):
            try:
                # search_depth="basic" is much faster
                res = await self.client.search(query, search_depth="basic", max_results=10)
                return res.get("results", [])
            except Exception as e:
                self.emit_cb("warning", f"Search failed for '{query}': {e}", "log")
                return []

        results_list = await asyncio.gather(*(fetch(q) for q in queries))
        
        seen_urls = set()
        approved_count = 0
        rejected_count = 0
        
        for results in results_list:
            for r in results:
                url = r.get("url", "")
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    
                    eval_result = BouncerAgent.evaluate_source(url)
                    if eval_result is None:
                        rejected_count += 1
                        continue
                        
                    approved_count += 1
                    # Push to Scraper Swarm instantly
                    source_meta = {
                        "title": r.get("title", "Untitled"),
                        "snippet": r.get("content", ""),
                        **eval_result
                    }
                    await self.scrape_queue.put(source_meta)
                    
        elapsed = time.time() - start_time
        self.emit_cb("complete", f"Search Swarm finished in {elapsed:.1f}s. Approved: {approved_count}, Rejected: {rejected_count}.", "log")
