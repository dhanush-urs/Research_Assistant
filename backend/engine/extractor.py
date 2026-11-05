import asyncio
import time
from typing import Callable, List
from llm import get_llm
from config import settings
from langchain_core.messages import HumanMessage
from utils.parser import safe_parse_json

# Use a highly parallelizable model for dense extraction (e.g. Haiku or Flash)
extractor_llm = get_llm("CLAIM_EXTRACTION", temperature=0.0)

class AtomicExtractorSwarm:
    def __init__(self, emit_cb: Callable, db_queue: asyncio.Queue):
        self.emit_cb = emit_cb
        self.db_queue = db_queue
        # High concurrency semaphore for LLM calls
        self.semaphore = asyncio.Semaphore(100)
        
    async def process_chunk(self, chunk_data: dict):
        async with self.semaphore:
            prompt = f"""Extract high-quality factual claims from the following document chunk.
Rules:
- You MUST extract an EXACT word-for-word quote from the source text that supports the atomic statement.
- Extract atomic (subject-predicate-object) facts. Do NOT summarize.

Output valid JSON ONLY matching this schema:
{{
  "claims": [
    {{
      "atomic_statement": "string",
      "exact_quote": "string",
      "subject": "string",
      "predicate": "string",
      "object": "string"
    }}
  ]
}}

--- Document ---
Source ID: {chunk_data['source_id']}
Chunk Content: {chunk_data['text']}
"""
            try:
                # In a real Deep Research deployment, use Batch APIs or heavily provisioned SLMs
                res = await extractor_llm.ainvoke([HumanMessage(content=prompt)])
                data = safe_parse_json(res.content)
                claims = data.get("claims", [])
                
                for c in claims:
                    # Enrich claim with source metadata
                    c["source_id"] = chunk_data["source_id"]
                    c["provenance_chunk_id"] = chunk_data["chunk_id"]
                    c["credibility_score"] = chunk_data["credibility_score"]
                    await self.db_queue.put(c)
                    
            except Exception as e:
                # Silently fail on rate limits/parsing errors in swarm mode
                pass

    async def worker(self, queue: asyncio.Queue):
        while True:
            chunk_data = await queue.get()
            try:
                # We spawn the extraction as an async task to keep the worker pulling chunks rapidly
                asyncio.create_task(self.process_chunk(chunk_data))
            finally:
                queue.task_done()
