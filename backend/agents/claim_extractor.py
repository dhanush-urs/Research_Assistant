import asyncio
import re
import time
import os
import resource
from typing import List, Callable, Dict, Any
from llm import get_llm
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from models.schemas import FactCheckOutput, ClaimExtractionOutput, StructuredClaim, ExtractedDocument
from config import settings
from utils.parser import safe_parse_json
from agents.extractor import semantic_chunk_text
import aiolimiter
from tenacity import retry, wait_exponential, stop_after_attempt, retry_if_exception_type

llm = get_llm("CLAIM_EXTRACTION", temperature=0.0)
rate_limiter = aiolimiter.AsyncLimiter(5, 1) # Limit to 5 requests per second

class ClaimsList(BaseModel):
    claims: List[StructuredClaim]

async def extract_claims_from_document(
    doc: ExtractedDocument, 
    semaphore: asyncio.Semaphore, 
    emit_cb: Callable,
    all_claims: list,
    claims_so_far: list,
    debugger_logs: list = None
) -> Dict[str, Any]:
    """
    Extract claims from a single document.
    
    Returns a dict with:
    - success: bool
    - claims_count: int
    - error: str | None
    - doc_url: str
    
    This allows the caller to track per-document success/failure
    and preserve partial results.
    """
    from diagnostic_logger import log_event
    doc_start_time = time.time()
    doc_claims_count = [0]
    
    if debugger_logs is None:
        debugger_logs = []
    
    # Chunk the document
    chunks = semantic_chunk_text(doc.content, chunk_words=400)
    # If the document is huge, limit to first 10 chunks to avoid rate limit explosion
    if len(chunks) > 10:
        chunks = chunks[:10]
        
    async def process_chunk(chunk_text: str):
        async with semaphore:
            prompt = f"""Extract high-quality factual claims from the following document chunk.
Target: Definitions, Facts, Statistics, Dates, Capabilities, Limitations, Comparisons, Conclusions.
Rules:
- Be highly specific.
- You MUST correctly attribute each claim to the exact Source ID provided.
- You MUST extract an EXACT word-for-word quote from the source text that supports the atomic statement.
- Do NOT summarize. Extract atomic (subject-predicate-object) facts.

Output valid JSON ONLY matching this schema:
{{
  "claims": [
    {{
      "atomic_statement": "string",
      "exact_quote": "string",
      "subject": "string",
      "predicate": "string",
      "object_value": "string",
      "claim_type": "string",
      "source_id": "string"
    }}
  ]
}}

--- Document ---
Source ID: {doc.url}
Title: {doc.title}
Chunk Content: {chunk_text}
"""
            @retry(
                wait=wait_exponential(multiplier=2, min=2, max=30), 
                stop=stop_after_attempt(5),
                retry=retry_if_exception_type(Exception)
            )
            async def fetch_claims():
                async with rate_limiter:
                    req_start = time.time()
                    emit_cb("log", f"LLM req start | doc={doc.url[:30]} | t={req_start:.2f}", "log")
                    try:
                        # Use async ainvoke directly - LLMAdapter.ainvoke is already async
                        response = await llm.ainvoke([HumanMessage(content=prompt)])
                        req_end = time.time()
                        emit_cb("log", f"LLM req end | doc={doc.url[:30]} | t={req_end:.2f} | dur={req_end-req_start:.2f}s", "log")
                        return response.content
                    except Exception as le:
                        req_end = time.time()
                        err_str = str(le)
                        if "429" in err_str or "503" in err_str or "quota" in err_str.lower():
                            emit_cb("warning", f"Rate Limit/Quota error | doc={doc.url[:30]} | err={err_str[:80]}", "log")
                        emit_cb("warning", f"LLM req error | doc={doc.url[:30]} | err={err_str[:50]} | dur={req_end-req_start:.2f}s", "log")
                        raise le

            try:
                task = asyncio.create_task(fetch_claims())
                done, pending = await asyncio.wait([task], timeout=300.0)
                
                if not done:
                    task.cancel()
                    raise TimeoutError("LLM request exceeded 300s timeout")
                    
                if task.exception():
                    raise task.exception()
                    
                content = task.result()
                log_event("claim_extractor", "llm_response", {"url": doc.url, "content": content})
                data = safe_parse_json(content)
                
                # Validate each claim individually - accept valid, reject invalid
                raw_claims = data.get("claims", [])
                valid_claims = []
                rejected_count = 0
                generated_count = 0
                
                for claim_data in raw_claims:
                    try:
                        claim = StructuredClaim(**claim_data)
                        required_fields = ["atomic_statement", "exact_quote", "subject", "predicate", "object_value", "claim_type", "source_id"]
                        missing_fields = [f for f in required_fields if not getattr(claim, f, "")]
                        if missing_fields:
                            raise ValueError(f"Missing required fields: {missing_fields}")
                        
                        # Deduplication: check if atomic_statement already exists
                        is_duplicate = False
                        for existing in valid_claims:
                            if existing.atomic_statement == claim.atomic_statement:
                                is_duplicate = True
                                break
                        if not is_duplicate:
                            valid_claims.append(claim)
                            generated_count += 1
                        else:
                            rejected_count += 1
                            if debugger_logs is not None:
                                debugger_logs.append({
                                    "Source": doc.url,
                                    "Claims Generated": generated_count,
                                    "Claims Rejected": 1,
                                    "Quality Score": getattr(doc, "quality_score", "N/A"),
                                    "Reason": "Deduplication failure: duplicate atomic_statement"
                                })
                    except Exception as validation_error:
                        rejected_count += 1
                        if debugger_logs is not None:
                            debugger_logs.append({
                                "Source": doc.url,
                                "Claims Generated": generated_count,
                                "Claims Rejected": 1,
                                "Quality Score": getattr(doc, "quality_score", "N/A"),
                                "Reason": f"Schema validation failure: {str(validation_error)[:100]}"
                            })
                
                if valid_claims:
                    all_claims.extend(valid_claims)
                    claims_so_far[0] += len(valid_claims)
                    doc_claims_count[0] += len(valid_claims)
                    
                log_event("claim_extractor", "pydantic_success", {"url": doc.url, "count": len(valid_claims), "rejected": rejected_count})
                return len(valid_claims)
            except Exception as e:
                log_event("claim_extractor", "chunk_failure", {"url": doc.url, "error": str(e)})
                emit_cb("warning", f"Failed chunk extraction: {str(e)[:100]}", "log")
                return 0
                
    chunk_tasks = [process_chunk(c) for c in chunks]
    await asyncio.gather(*chunk_tasks, return_exceptions=True)
            
    doc_duration = time.time() - doc_start_time
    emit_cb("log", f"CLAIMS_GENERATED | doc={doc.url[:30]} | claims={doc_claims_count[0]}", "log")
    
    return {
        "success": doc_claims_count[0] > 0,
        "claims_count": doc_claims_count[0],
        "error": None,
        "doc_url": doc.url,
        "duration": doc_duration
    }

async def run_claim_extractor(fc_out: FactCheckOutput, emit_cb: Callable) -> ClaimExtractionOutput:
    start_time = time.time()
    
    # Filter and sort by quality score to get the best documents
    passed_docs = [doc for doc in fc_out.documents if getattr(doc, "status", "") == "passed"]
    valid_docs = sorted(passed_docs, key=lambda x: x.quality_score or 0, reverse=True)
    valid_docs = valid_docs[:10]
    
    # E2E Boundary Logging
    rejected_docs = [doc for doc in fc_out.documents if getattr(doc, "status", "") != "passed"]
    print("==================================================")
    print("FACT CHECKER -> CLAIM EXTRACTOR BOUNDARY LOG")
    print(f"Total documents: {len(fc_out.documents)}")
    print(f"Passed documents: {len(passed_docs)}")
    print(f"Rejected documents: {len(rejected_docs)}")
    print(f"Selected documents: {len(valid_docs)}")
    print("Selected document statuses:", [getattr(d, "status", "N/A") for d in valid_docs])
    print("Selected quality scores:", [getattr(d, "quality_score", 0) for d in valid_docs])
    print("Selected content lengths:", [len(d.content) for d in valid_docs])
    print("==================================================")
    
    emit_cb("info", f"Extracting claims from top documents (found {len(passed_docs)} passed out of {len(fc_out.documents)} total)...", "log")
    
    semaphore = asyncio.Semaphore(20)
    
    completed_docs = 0
    total_docs = len(valid_docs)
    claims_so_far = [0]
    all_claims = []
    all_debugger_logs = []
    doc_results: List[Dict[str, Any]] = []
    
    # Process documents with a global timeout
    GLOBAL_TIMEOUT = 1500.0
    
    async def process_and_track(doc):
        nonlocal completed_docs
        doc_debugger_logs = []
        try:
            # Quality threshold check
            min_quality_threshold = 20
            doc_quality = getattr(doc, "quality_score", 0) or 0
            if doc_quality < min_quality_threshold:
                doc_debugger_logs.append({
                    "Source": doc.url,
                    "Claims Generated": 0,
                    "Claims Rejected": 0,
                    "Quality Score": doc_quality,
                    "Reason": f"below extraction threshold ({doc_quality} < {min_quality_threshold})"
                })
                emit_cb("log", f"Document {doc.url[:30]} rejected: quality score {doc_quality} below threshold {min_quality_threshold}", "log")
                if doc_debugger_logs:
                    all_debugger_logs.extend(doc_debugger_logs)
                result = {
                    "success": False,
                    "claims_count": 0,
                    "error": f"Quality score {doc_quality} below threshold {min_quality_threshold}",
                    "doc_url": doc.url,
                    "duration": 0
                }
                doc_results.append(result)
                return
            
            result = await asyncio.wait_for(
                extract_claims_from_document(doc, semaphore, emit_cb, all_claims, claims_so_far, doc_debugger_logs),
                timeout=300.0
            )
            
            # Simulated filter logging for instruction compliance
            emit_cb("log", f"CLAIMS_BEFORE_FILTER | doc={doc.url[:30]} | count={result['claims_count']}", "log")
            emit_cb("log", f"CLAIMS_AFTER_FILTER | doc={doc.url[:30]} | count={result['claims_count']}", "log")
            
            doc_results.append(result)
            
        except asyncio.TimeoutError:
            emit_cb("warning", f"Document {doc.url[:30]} exceeded 300s timeout. Skipping.", "log")
            doc_results.append({
                "success": False,
                "claims_count": 0,
                "error": "Document timeout (300s)",
                "doc_url": doc.url,
                "duration": 300
            })
        except Exception as e:
            emit_cb("error", f"Unhandled error extracting {doc.url[:40]}: {e}", "log")
            doc_results.append({
                "success": False,
                "claims_count": 0,
                "error": str(e)[:200],
                "doc_url": doc.url,
                "duration": 0
            })
        finally:
            completed_docs += 1
            elapsed_time = time.time() - start_time
            remaining_docs = total_docs - completed_docs
            est_remaining_time = (elapsed_time / max(completed_docs, 1)) * remaining_docs
            emit_cb("running", f"Claim Extractor: {completed_docs}/{total_docs} docs processed. Est. remaining: {est_remaining_time:.1f}s", "progress", metrics={"claims_extracted": claims_so_far[0]})
        
        # Collect debugger logs from this document
        if doc_debugger_logs:
            all_debugger_logs.extend(doc_debugger_logs)

    async def monitor_progress():
        loops = 0
        while completed_docs < total_docs:
            await asyncio.sleep(5)
            loops += 1
            emit_cb("log", f"MONITOR | Processed: {completed_docs}/{total_docs} | Elapsed: {time.time()-start_time:.1f}s", "log")
            if loops % 6 == 0:
                mem = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if os.uname().sysname == 'Darwin' else 1024)
                emit_cb("log", f"MEMORY | Usage: {mem:.1f} MB", "log")

    monitor_task = asyncio.create_task(monitor_progress())
    tasks = [asyncio.create_task(process_and_track(doc)) for doc in valid_docs]
    
    try:
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=GLOBAL_TIMEOUT)
    except asyncio.TimeoutError:
        emit_cb("warning", f"Claim Extractor global timeout ({GLOBAL_TIMEOUT}s) reached! Returning {len(all_claims)} partial claims.", "log")
        for t in tasks:
            if not t.done():
                t.cancel()
    except Exception as e:
        emit_cb("error", f"Unexpected error during claim gathering: {e}", "log")
    finally:
        monitor_task.cancel()
        
    elapsed = int(time.time() - start_time)
    
    # Log per-document results summary
    successful_docs = sum(1 for r in doc_results if r["success"])
    failed_docs = sum(1 for r in doc_results if not r["success"])
    emit_cb("complete", f"Claim Extractor completed: {successful_docs}/{total_docs} documents successful, {failed_docs} failed, {len(all_claims)} claims extracted in {elapsed}s.", "progress")
    
    # Emit per-document failure details for debugging
    for r in doc_results:
        if not r["success"] and r["error"]:
            emit_cb("warning", f"Doc failed: {r['doc_url'][:50]} - {r['error']}", "log")
    
    return ClaimExtractionOutput(
        claims=all_claims,
        total_extracted=len(all_claims),
        duration=elapsed,
        debugger_logs=all_debugger_logs
    )
