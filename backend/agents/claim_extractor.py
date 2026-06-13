import asyncio
import re
import time
from typing import List, Callable
from llm import get_llm
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from models.schemas import FactCheckOutput, ClaimExtractionOutput, StructuredClaim, ExtractedDocument
from config import settings
from utils.parser import safe_parse_json
from utils.retries import with_retries

llm = get_llm(settings.claim_model, temperature=0.0)

class ClaimsList(BaseModel):
    claims: List[StructuredClaim]

async def extract_claims_from_document(doc: ExtractedDocument, semaphore: asyncio.Semaphore, emit_cb: Callable) -> List[StructuredClaim]:
    doc_start_time = time.time()
    async with semaphore:
        # Chunk document text to max 1500 chars to avoid overwhelming the prompt
        chunked_content = doc.content[:1500]
        
        prompt = f"""Extract high-quality factual claims from the following document.
Target: Definitions, Facts, Statistics, Dates, Capabilities, Limitations, Comparisons, Conclusions.
Rules:
- Be highly specific.
- You MUST correctly attribute each claim to the exact Source ID provided.
- Limit to 5 most important claims per document.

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

--- Document ---
Source ID: {doc.url}
Title: {doc.title}
Content: {chunked_content}
"""
        async def fetch_claims():
            response = await llm.ainvoke([HumanMessage(content=prompt)])
            return response.content

        try:
            # Enforce strict 20-second timeout per document
            content = await asyncio.wait_for(with_retries(fetch_claims, max_retries=1, base_delay=1), timeout=20.0)
            data = safe_parse_json(content)
            result = ClaimsList(**data)
            claims = result.claims
        except Exception as e:
            emit_cb("warning", f"Failed to extract claims for {doc.url[:50]}: {str(e)}. Using fallback.", "log")
            # Fallback to Regex / NLP sentence extraction if LLM fails or times out
            claims = []
            sentences = re.split(r'(?<=[.!?])\s+', doc.content)
            doc_claims = 0
            for s in sentences:
                if len(s) > 40 and (any(char.isdigit() for char in s) or "is defined" in s or "can" in s):
                    claims.append(StructuredClaim(
                        claim=s.strip(),
                        subject="Fallback Extraction",
                        value=s.strip()[:50],
                        claim_type="fact",
                        source_id=doc.url
                    ))
                    doc_claims += 1
                if doc_claims >= 5:
                    break
                    
        doc_duration = time.time() - doc_start_time
        emit_cb("log", f"Document ID: {doc.url[:40]} | Size: {doc.word_count} words | Start: {doc_start_time:.2f} | End: {time.time():.2f} | Duration: {doc_duration:.2f}s", "log")
        return claims

async def run_claim_extractor(fc_out: FactCheckOutput, emit_cb: Callable) -> ClaimExtractionOutput:
    start_time = time.time()
    
    # Filter and sort by quality score to get the best documents
    valid_docs = sorted(fc_out.documents, key=lambda x: x.quality_score or 0, reverse=True)
    
    emit_cb("info", f"Extracting claims from {len(valid_docs)} documents...", "log")
    
    semaphore = asyncio.Semaphore(10)
    
    completed_docs = 0
    total_docs = len(valid_docs)
    claims_so_far = [0]
    all_claims = []
    
    # Process documents with a global timeout just below the 120s pipeline timeout (e.g. 110s)
    GLOBAL_TIMEOUT = 110.0
    
    async def process_and_track(doc):
        nonlocal completed_docs
        try:
            res = await extract_claims_from_document(doc, semaphore, emit_cb)
            if res:
                all_claims.extend(res)
                claims_so_far[0] += len(res)
        except Exception as e:
            emit_cb("error", f"Unhandled error extracting {doc.url[:40]}: {e}", "log")
        finally:
            completed_docs += 1
            elapsed_time = time.time() - start_time
            remaining_docs = total_docs - completed_docs
            est_remaining_time = (elapsed_time / max(completed_docs, 1)) * remaining_docs
            emit_cb("running", f"Claim Extractor: {completed_docs}/{total_docs} docs processed. Est. remaining: {est_remaining_time:.1f}s", "progress", metrics={"claims_extracted": claims_so_far[0]})

    tasks = [asyncio.create_task(process_and_track(doc)) for doc in valid_docs]
    
    try:
        # Wait for all tasks but impose an overall timeout
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=GLOBAL_TIMEOUT)
    except asyncio.TimeoutError:
        emit_cb("warning", f"Claim Extractor global timeout ({GLOBAL_TIMEOUT}s) reached! Returning {len(all_claims)} partial claims.", "log")
        # Cancel remaining tasks so they don't leak
        for t in tasks:
            if not t.done():
                t.cancel()
    except Exception as e:
        emit_cb("error", f"Unexpected error during claim gathering: {e}", "log")
        
    elapsed = int(time.time() - start_time)
    emit_cb("complete", f"Claim Extractor completed: {completed_docs}/{total_docs} documents processed, {len(all_claims)} claims extracted in {elapsed}s.", "progress")
    
    return ClaimExtractionOutput(
        claims=all_claims,
        total_extracted=len(all_claims),
        duration=elapsed
    )
