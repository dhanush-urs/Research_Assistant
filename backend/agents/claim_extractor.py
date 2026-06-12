import asyncio
import re
import time
from typing import List, Callable
from llm import get_llm
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from models.schemas import FactCheckOutput, ClaimExtractionOutput, StructuredClaim, ExtractedDocument
from config import settings
import json

llm = get_llm(settings.claim_model, temperature=0.0)

class ClaimsList(BaseModel):
    claims: List[StructuredClaim]

async def extract_claims_from_batch(batch: List[ExtractedDocument], semaphore: asyncio.Semaphore, emit_cb: Callable) -> List[StructuredClaim]:
    async with semaphore:
        docs_text = ""
        for i, doc in enumerate(batch):
            docs_text += f"\n--- Document {i+1} ---\nSource ID: {doc.url}\nTitle: {doc.title}\nContent: {doc.content[:1500]}\n"
            
        prompt = f"""Extract high-quality factual claims from the following documents.
Target: Definitions, Facts, Statistics, Dates, Capabilities, Limitations, Comparisons, Conclusions.
Rules:
- Be highly specific.
- You MUST correctly attribute each claim to the exact Source ID provided.
- Limit to 10 most important claims per document.

Output valid JSON ONLY matching this schema:
{{
  "claims": [
    {{
      "claim": "string",
      "subject": "string",
      "value": "string",
      "claim_type": "string",
      "source_id": "string"
    }}
  ]
}}

{docs_text}
"""
        max_retries = 2
        for attempt in range(max_retries):
            try:
                response = await llm.ainvoke([HumanMessage(content=prompt)])
                content = response.content.replace("```json", "").replace("```", "").strip()
                data = json.loads(content)
                result = ClaimsList(**data)
                return result.claims
            except Exception as e:
                if attempt < max_retries - 1:
                    continue
                break
                
        # Fallback to Regex / NLP sentence extraction if LLM fails
        fallback_claims = []
        for doc in batch:
            sentences = re.split(r'(?<=[.!?])\s+', doc.content)
            doc_claims = 0
            for s in sentences:
                if len(s) > 40 and (any(char.isdigit() for char in s) or "is defined" in s or "can" in s):
                    fallback_claims.append(StructuredClaim(
                        claim=s.strip(),
                        subject="Fallback Extraction",
                        value=s.strip()[:50],
                        claim_type="fact",
                        source_id=doc.url
                    ))
                    doc_claims += 1
                if doc_claims >= 5:
                    break
        return fallback_claims

async def run_claim_extractor(fc_out: FactCheckOutput, emit_cb: Callable) -> ClaimExtractionOutput:
    start_time = time.time()
    
    # 1. Filter and sort by quality score to get the best documents
    valid_docs = sorted(fc_out.documents, key=lambda x: x.quality_score or 0, reverse=True)
    
    emit_cb("info", f"Extracting claims from {len(valid_docs)} documents...", "log")
    
    # 2. Batch documents to reduce LLM calls
    batch_size = 5
    batches = [valid_docs[i:i + batch_size] for i in range(0, len(valid_docs), batch_size)]
    
    semaphore = asyncio.Semaphore(50)
    
    tasks = []
    completed_batches = 0
    total_batches = len(batches)
    
    async def process_and_track(batch):
        nonlocal completed_batches
        res = await extract_claims_from_batch(batch, semaphore, emit_cb)
        completed_batches += 1
        emit_cb("running", f"Claim Extractor: {completed_batches}/{total_batches} batches processed", "progress")
        return res

    tasks = [process_and_track(batch) for batch in batches]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    all_claims = []
    for res in results:
        if isinstance(res, list):
            all_claims.extend(res)
            
    elapsed = int(time.time() - start_time)
    emit_cb("info", f"Extracted {len(all_claims)} total claims in {elapsed}s", "log")
    
    return ClaimExtractionOutput(
        claims=all_claims,
        total_extracted=len(all_claims),
        duration=elapsed
    )
