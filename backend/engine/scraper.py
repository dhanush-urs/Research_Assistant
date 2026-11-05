import asyncio
import httpx
import re
import trafilatura
from typing import Callable
from bs4 import BeautifulSoup

class SemanticChunker:
    @staticmethod
    def chunk_text(text: str, chunk_words: int = 300) -> list[str]:
        """Slices document into strict 300-word context windows."""
        sentences = re.split(r'(?<=[.!?])\s+', text)
        chunks = []
        current_chunk = []
        current_words = 0
        
        for s in sentences:
            s = s.strip()
            if not s: continue
            
            words = len(s.split())
            if current_words + words > chunk_words and current_chunk:
                chunks.append(" ".join(current_chunk))
                current_chunk = [s]
                current_words = words
            else:
                current_chunk.append(s)
                current_words += words
                
        if current_chunk:
            chunks.append(" ".join(current_chunk))
        return chunks

class ScraperSwarm:
    def __init__(self, emit_cb: Callable, chunk_queue: asyncio.Queue):
        self.emit_cb = emit_cb
        self.chunk_queue = chunk_queue
        # High concurrency limits for async scraping
        self.limits = httpx.Limits(max_keepalive_connections=100, max_connections=200)
        self.headers = {"User-Agent": "DeepResearchBot/1.0 (+http://agent.os)"}
        
    async def process_source(self, client: httpx.AsyncClient, source_meta: dict):
        url = source_meta["url"]
        try:
            # Attempt rapid fetch
            resp = await client.get(url, follow_redirects=True, timeout=10.0)
            if resp.status_code != 200:
                return
                
            text = trafilatura.extract(resp.text)
            if not text:
                soup = BeautifulSoup(resp.text, 'lxml')
                for tag in ['script', 'style', 'nav', 'header', 'footer']:
                    for e in soup.find_all(tag): e.decompose()
                text = soup.get_text(separator=' ', strip=True)
                
            if len(text.split()) < 50:
                return # Discard thin content
                
            # Chunk and queue
            chunks = SemanticChunker.chunk_text(text, 300)
            for i, chunk in enumerate(chunks):
                await self.chunk_queue.put({
                    "source_id": source_meta.get("url"),
                    "title": source_meta.get("title"),
                    "chunk_id": f"{source_meta['url']}_chk_{i}",
                    "text": chunk,
                    "tier": source_meta.get("tier"),
                    "credibility_score": source_meta.get("credibility_score")
                })
        except Exception as e:
            # We fail silently in a swarm to maintain throughput
            pass

    async def worker(self, queue: asyncio.Queue):
        async with httpx.AsyncClient(limits=self.limits, headers=self.headers) as client:
            while True:
                source_meta = await queue.get()
                try:
                    await self.process_source(client, source_meta)
                finally:
                    queue.task_done()
