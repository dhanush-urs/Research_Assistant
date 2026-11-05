"""
Claim Extractor Agent Plugin for Research OS.

Migrated from the original claim_extractor.py to use the AgentPlugin interface.
"""

import asyncio
import re
import time
import os
import resource
from typing import Dict, Any, Optional, Callable
from datetime import datetime

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import FactCheckOutput, ClaimExtractionOutput, StructuredClaim, ExtractedDocument
from config import settings
from utils.parser import safe_parse_json
from agents.extractor import semantic_chunk_text
import aiolimiter
from tenacity import retry, wait_exponential, stop_after_attempt, retry_if_exception_type
from llm import get_llm
from langchain_core.messages import HumanMessage


rate_limiter = aiolimiter.AsyncLimiter(1, 1)


class ClaimExtractorAgent(AgentPlugin):
    """
    Claim extractor agent plugin for Research OS.
    
    Extracts structured claims from documents using LLM with rate limiting.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._rate_limiter = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return claim extractor agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Claim Extractor",
            version="2.0.0",
            description="Claim extraction agent that extracts structured claims from documents with rate limiting",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "claim_extraction": True,
                "structured_claims": True,
                "rate_limiting": True,
                "parallel_processing": True
            },
            tags=["extraction", "claims", "structured"]
        )
    
    async def initialize(self) -> None:
        """Initialize the claim extractor agent"""
        self._llm = get_llm("CLAIM_EXTRACTION", temperature=0.0)
        self._rate_limiter = aiolimiter.AsyncLimiter(5, 1)  # Increased from 1 to 5 req/sec
        
        # Create fallback output
        self._fallback_output = ClaimExtractionOutput(
            claims=[],
            total_extracted=0,
            duration=0
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the claim extractor agent"""
        self._llm = None
        self._rate_limiter = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check claim extractor agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate claim extractor agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return claim extractor agent capabilities"""
        return {
            "claim_extraction": True,
            "structured_claims": True,
            "rate_limiting": True,
            "parallel_processing": True,
            "max_parallel_docs": 20,
            "rate_limit_rps": 5
        }
    
    async def dependencies(self) -> list:
        """Return claim extractor agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """Plan execution strategy for the given input"""
        fact_check_output = input_data.context.get("fact_checker")
        
        if fact_check_output:
            doc_count = len(fact_check_output.get("documents", []))
        else:
            doc_count = 0
        
        return {
            "strategy": "parallel_extraction",
            "estimated_duration": 1500,
            "batch_size": min(doc_count, 20),
            "requires_llm": True,
            "rate_limited": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """Execute the claim extractor agent's primary function"""
        start_time = time.time()
        
        try:
            # Extract fact check output from context
            fact_check_output = input_data.context.get("fact_checker")
            if not fact_check_output:
                raise ValueError("No fact check output provided in context")
            
            # Convert to FactCheckOutput if it's a dict
            if isinstance(fact_check_output, dict):
                fact_check_output = FactCheckOutput(**fact_check_output)
            
            print(f"[DEBUG plugin] fact_check_output.documents: {len(fact_check_output.documents)}")
            for i, d in enumerate(fact_check_output.documents):
                print(f"  doc {i}: {d.url[:50]} quality={d.quality_score} status={d.status}")
            
            # Call the original run_claim_extractor logic
            result = await run_claim_extractor(
                fact_check_output,
                self._emit_callback or (lambda *args, **kwargs: None),
                self._llm,
                self._rate_limiter
            )
            
            print(f"[DEBUG plugin] run_claim_extractor returned: {result.total_extracted} claims")
            
            elapsed = int(time.time() - start_time)
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "claims_extracted": result.total_extracted,
                    "documents_processed": len(fact_check_output.documents)
                }
            )
            
        except Exception as e:
            print(f"[DEBUG plugin] ERROR: {e}")
            import traceback
            traceback.print_exc()
            self._record_error(str(e))
            
            elapsed = int(time.time() - start_time)
            
            return AgentOutput(
                result=self._fallback_output.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(e)}
            )
    
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """Resume execution from a checkpoint"""
        # For claim extractor, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """Cancel ongoing execution"""
        self._update_status(PluginStatus.CANCELLED)
    
    async def checkpoint(self) -> AgentCheckpoint:
        """Create a checkpoint of current execution state"""
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.utcnow(),
            state={},  # Claim extractor is stateless
            progress=1.0,
            status=self._status
        )


class ClaimsList:
    """Wrapper for claims list - handles both {'claims': [...]} and [...] formats"""
    def __init__(self, *args, **kwargs):
        # Handle various input formats
        if len(args) == 1 and isinstance(args[0], list):
            # Direct list passed as positional arg: ClaimsList([...])
            self.claims = args[0]
        elif len(args) == 1 and isinstance(args[0], dict):
            # Dict passed as positional arg: ClaimsList({"claims": [...]})
            self.claims = args[0].get('claims', [])
        elif 'claims' in kwargs:
            # Keyword arg: ClaimsList(claims=[...]) or ClaimsList(claims={"claims": [...]})
            claims_val = kwargs['claims']
            if isinstance(claims_val, list):
                self.claims = claims_val
            elif isinstance(claims_val, dict):
                self.claims = claims_val.get('claims', [])
            else:
                self.claims = []
        elif args and isinstance(args[0], list):
            self.claims = args[0]
        else:
            self.claims = []


async def extract_claims_from_document(
    doc: ExtractedDocument, 
    semaphore: asyncio.Semaphore, 
    emit_cb: Callable,
    all_claims: list,
    claims_so_far: list,
    llm: Any,
    rate_limiter: Any
) -> int:
    """Extract claims from a single document"""
    from diagnostic_logger import log_event
    doc_start_time = time.time()
    doc_claims_count = [0]
    
    print(f"[DEBUG extract_claims] processing {doc.url[:50]}")
    
    # Chunk the document - reduced to 1 chunk per document to minimize LLM calls
    chunks = semantic_chunk_text(doc.content, chunk_words=800)
    if len(chunks) > 1:
        chunks = chunks[:1]
    print(f"[DEBUG extract_claims] chunks: {len(chunks)}")
    
    async def process_chunk(chunk_text: str):
        async with semaphore:
            prompt = f"""Extract 3-5 key factual claims from this text. Output JSON only in this exact format:
{{"claims": [{{"atomic_statement": "claim text", "exact_quote": "supporting quote", "subject": "subject", "predicate": "predicate", "object_value": "object", "claim_type": "fact", "source_id": "{doc.url}"}}]}}

Source: {doc.url}
Title: {doc.title}
Content: {chunk_text[:2000]}"""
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
                        print(f"[DEBUG fetch_claims] calling llm.ainvoke for {doc.url[:30]}")
                        # Use async ainvoke directly - LLMAdapter.ainvoke is already async
                        response = await llm.ainvoke([HumanMessage(content=prompt)])
                        req_end = time.time()
                        print(f"[DEBUG fetch_claims] llm.ainvoke returned for {doc.url[:30]} in {req_end-req_start:.2f}s")
                        emit_cb("log", f"LLM req end | doc={doc.url[:30]} | t={req_end:.2f} | dur={req_end-req_start:.2f}s", "log")
                        return response.content
                    except Exception as le:
                        req_end = time.time()
                        err_str = str(le)
                        if "429" in err_str or "503" in err_str or "quota" in err_str.lower():
                            emit_cb("warning", f"Rate Limit/Quota error | doc={doc.url[:30]} | err={err_str[:80]}", "log")
                        emit_cb("warning", f"LLM req error | doc={doc.url[:30]} | err={err_str[:50]} | dur={req_end-req_start:.2f}s", "log")
                        print(f"[DEBUG fetch_claims] ERROR for {doc.url[:30]}: {le}")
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
                print(f"[DEBUG LLM response] doc={doc.url[:30]} len={len(content)} preview={content[:200]}")
                emit_cb("log", f"LLM RAW RESPONSE | doc={doc.url[:30]} | len={len(content)} | preview={content[:200]}", "log")
                log_event("claim_extractor", "llm_response", {"url": doc.url, "content": content})
                data = safe_parse_json(content)
                print(f"[DEBUG parsed JSON] doc={doc.url[:30]} type={type(data)} keys={list(data.keys()) if isinstance(data, dict) else 'not_dict'} claims_count={len(data.get('claims', [])) if isinstance(data, dict) else (len(data) if isinstance(data, list) else 0)}")
                emit_cb("log", f"LLM PARSED JSON | doc={doc.url[:30]} | keys={list(data.keys()) if isinstance(data, dict) else 'not_dict'} | claims_count={len(data.get('claims', [])) if isinstance(data, dict) else (len(data) if isinstance(data, list) else 0)}", "log")
                # Handle both {"claims": [...]} and [...] formats
                result = ClaimsList(data)
                
                if result.claims:
                    all_claims.extend(result.claims)
                    claims_so_far[0] += len(result.claims)
                    doc_claims_count[0] += len(result.claims)
                    
                log_event("claim_extractor", "pydantic_success", {"url": doc.url, "count": len(result.claims)})
                return len(result.claims)
            except Exception as e:
                log_event("claim_extractor", "chunk_failure", {"url": doc.url, "error": str(e)})
                emit_cb("warning", f"Failed chunk extraction: {str(e)[:100]}", "log")
                return 0
                
    chunk_tasks = [process_chunk(c) for c in chunks]
    await asyncio.gather(*chunk_tasks, return_exceptions=True)
    
    doc_duration = time.time() - doc_start_time
    emit_cb("log", f"CLAIMS_GENERATED | doc={doc.url[:30]} | claims={doc_claims_count[0]}", "log")
    return doc_claims_count[0]


async def run_claim_extractor(
    fc_out: FactCheckOutput, 
    emit_cb: Callable,
    llm: Any,
    rate_limiter: Any
) -> ClaimExtractionOutput:
    """
    Original run_claim_extractor function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    start_time = time.time()
    
    # Filter and sort by quality score to get the best documents
    valid_docs = sorted(fc_out.documents, key=lambda x: x.quality_score or 0, reverse=True)
    
    # Only process top 10 documents to avoid timeout
    valid_docs = valid_docs[:10]
    
    print(f"[DEBUG run_claim_extractor] valid_docs: {len(valid_docs)}")
    for i, d in enumerate(valid_docs):
        print(f"  doc {i}: {d.url[:50]} quality={d.quality_score} status={d.status} content_len={len(d.content)}")
    
    emit_cb("info", f"Extracting claims from {len(valid_docs)} documents...", "log")
    
    semaphore = asyncio.Semaphore(2)  # Reduced concurrency to 2
    
    completed_docs = 0
    total_docs = len(valid_docs)
    claims_so_far = [0]
    all_claims = []
    
    GLOBAL_TIMEOUT = 1500.0
    
    async def process_and_track(doc):
        nonlocal completed_docs
        try:
            count = await asyncio.wait_for(
                extract_claims_from_document(doc, semaphore, emit_cb, all_claims, claims_so_far, llm, rate_limiter),
                timeout=300.0
            )
            
            emit_cb("log", f"CLAIMS_BEFORE_FILTER | doc={doc.url[:30]} | count={count}", "log")
            emit_cb("log", f"CLAIMS_AFTER_FILTER | doc={doc.url[:30]} | count={count}", "log")
            
        except asyncio.TimeoutError:
            emit_cb("warning", f"Document {doc.url[:30]} exceeded 30s timeout. Skipping.", "log")
        except Exception as e:
            emit_cb("error", f"Unhandled error extracting {doc.url[:40]}: {e}", "log")
        finally:
            completed_docs += 1
            elapsed_time = time.time() - start_time
            remaining_docs = total_docs - completed_docs
            est_remaining_time = (elapsed_time / max(completed_docs, 1)) * remaining_docs
            emit_cb("running", f"Claim Extractor: {completed_docs}/{total_docs} docs processed. Est. remaining: {est_remaining_time:.1f}s", "progress", metrics={"claims_extracted": claims_so_far[0]})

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
    emit_cb("complete", f"Claim Extractor completed: {completed_docs}/{total_docs} documents processed, {len(all_claims)} claims extracted in {elapsed}s.", "progress")
    
    return ClaimExtractionOutput(
        claims=all_claims,
        total_extracted=len(all_claims),
        duration=elapsed
    )
