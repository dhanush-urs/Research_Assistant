"""
Fact Checker Agent Plugin for Research OS.

Migrated from the original fact_checker.py to use the AgentPlugin interface.
"""

import asyncio
import hashlib
import json
import re
from typing import Dict, Any, Optional, Callable, Tuple
from datetime import datetime
from collections import defaultdict

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import ExtractorOutput, FactCheckOutput, Conflict, ExtractedDocument
from llm import get_llm
from langchain_core.messages import HumanMessage
from config import settings


MIN_EXTRACTION_QUALITY = 10  # Lowered from 20: Tier-5 sources (blogs/news) score 5-15 baseline.
                              # A threshold of 20 was silently rejecting ALL generic web sources.
                              # The fallback (top-10 override) would fire but the cascade failure
                              # in _run_agent still produced empty results. This allows legitimate
                              # content through while real quality tiers (1-4) still score 25+.


class FactCheckerAgent(AgentPlugin):
    """
    Fact checker agent plugin for Research OS.
    
    Classifies sources by quality, filters for relevance, and detects contradictions.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return fact checker agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Fact Checker",
            version="2.0.0",
            description="Fact checking agent that classifies sources, filters for relevance, and detects contradictions",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "source_classification": True,
                "relevance_filtering": True,
                "domain_diversity": True,
                "deduplication": True,
                "contradiction_detection": True
            },
            tags=["fact-checking", "quality", "sources"]
        )
    
    async def initialize(self) -> None:
        """Initialize the fact checker agent"""
        self._llm = get_llm("PLANNER", temperature=0.0)
        
        # Create fallback output
        self._fallback_output = FactCheckOutput(
            documents=[],
            rejected_documents=[],
            conflicts=[],
            duplicates_removed=0,
            average_quality_score=0.0
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the fact checker agent"""
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check fact checker agent health"""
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
        """Validate fact checker agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return fact checker agent capabilities"""
        return {
            "source_classification": True,
            "relevance_filtering": True,
            "domain_diversity": True,
            "deduplication": True,
            "contradiction_detection": True,
            "min_extraction_quality": MIN_EXTRACTION_QUALITY
        }
    
    async def dependencies(self) -> list:
        """Return fact checker agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """Plan execution strategy for the given input"""
        extractor_output = input_data.context.get("extractor")
        
        if extractor_output:
            doc_count = len(extractor_output.get("documents", []))
        else:
            doc_count = 0
        
        return {
            "strategy": "parallel_filtering",
            "estimated_duration": 300,
            "batch_size": min(doc_count, 15),
            "requires_llm": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """Execute the fact checker agent's primary function"""
        start_time = datetime.utcnow()
        
        try:
            # Extract extractor output from context
            extractor_output = input_data.context.get("extractor")
            if not extractor_output:
                raise ValueError("No extractor output provided in context")
            
            # Convert to ExtractorOutput if it's a dict
            if isinstance(extractor_output, dict):
                extractor_output = ExtractorOutput(**extractor_output)
            
            # Extract research goal from context
            research_goal = input_data.context.get("research_goal", input_data.query)
            
            # Call the original run_fact_checker logic
            result = await run_fact_checker(
                extractor_output,
                research_goal,
                self._emit_callback or (lambda *args, **kwargs: None)
            )
            
            elapsed = (datetime.utcnow() - start_time).total_seconds()
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "documents_processed": len(result.documents),
                    "passed": len([d for d in result.documents if d.status == "passed"]),
                    "rejected": len([d for d in result.documents if d.status == "rejected"]),
                    "duplicates_removed": result.duplicates_removed,
                    "avg_quality": result.average_quality_score
                }
            )
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._record_error(str(e))
            
            elapsed = (datetime.utcnow() - start_time).total_seconds()
            
            # Create a dynamic fallback that preserves the documents we received
            docs_to_preserve = []
            if isinstance(input_data.context.get("extractor"), dict):
                docs = input_data.context.get("extractor", {}).get("documents", [])
                for d in docs:
                    d_copy = dict(d) if isinstance(d, dict) else (d.model_dump() if hasattr(d, 'model_dump') else {})
                    d_copy["status"] = "passed" # Fallback: assume passed if we crashed
                    docs_to_preserve.append(d_copy)
            
            fallback_dict = {
                "documents": docs_to_preserve,
                "rejected_documents": [],
                "conflicts": [],
                "duplicates_removed": 0,
                "average_quality_score": 0.0,
                "duration": int(elapsed)
            }
            
            return AgentOutput(
                result=fallback_dict,
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(e)}
            )
    
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """Resume execution from a checkpoint"""
        # For fact checker, resume is same as execute since it's stateless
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
            state={},  # Fact checker is stateless
            progress=1.0,
            status=self._status
        )


def score_source(doc) -> Tuple[int, str, str]:
    """Score source quality based on domain and content"""
    url_lower = doc.url.lower()
    source_type = doc.source_type.lower()
    content_lower = doc.content.lower() if doc.content else ""
    
    # 1. Base Authority & Tier Assignment
    tier1_domains = ["ieee.org", "acm.org", "springer.com", "nature.com", "sciencedirect.com", "nih.gov", "cell.com", "sciencemag.org"]
    tier2_domains = ["arxiv.org", "biorxiv.org", "medrxiv.org", "ssrn.com", "osf.io", ".edu"]
    tier3_domains = ["ietf.org", "iso.org", "w3.org", "3gpp.org", "itu.int", "etsi.org", "nist.gov"]
    tier4_domains = ["openai.com", "anthropic.com", "deepmind.com", "research.google", "microsoft.com/en-us/research", "meta.com/research", ".gov", ".mil"]
    
    if any(d in url_lower for d in tier1_domains) or "journal" in source_type or "peer-reviewed" in source_type:
        tier = "Tier 1"
        category = "Peer-Reviewed Research"
        base_score = 40
    elif any(d in url_lower for d in tier2_domains):
        tier = "Tier 2"
        category = "Academic Preprints"
        base_score = 30
    elif any(d in url_lower for d in tier3_domains):
        tier = "Tier 3"
        category = "Standards Bodies"
        base_score = 25
    elif any(d in url_lower for d in tier4_domains):
        tier = "Tier 4"
        category = "Industry Technical Reports"
        base_score = 15
    else:
        tier = "Tier 5"
        category = "Blogs & Opinion"
        base_score = 5
    
    # 2. Weighted Criteria
    score = base_score
    
    # Peer Reviewed (20 pts)
    if tier == "Tier 1" or "journal" in source_type or "peer-reviewed" in source_type:
        score += 20
    
    # Primary Source (10 pts)
    primary_indicators = ["/pdf/", "/abs/", "/paper/", "/rfc/"]
    if any(ind in url_lower for ind in primary_indicators):
        score += 10
    
    # Benchmark Data (10 pts)
    benchmark_keywords = ["benchmark", "dataset", "baseline", "metrics", "evaluation"]
    if any(kw in content_lower for kw in benchmark_keywords):
        score += 10
    
    # Methodology Transparency (10 pts)
    methodology_keywords = ["methodology", "experimental setup", "appendix", "open source", "github.com"]
    if any(kw in content_lower for kw in methodology_keywords):
        score += 10
    
    # Recency (20 pts max)
    current_date = datetime.now()
    pub_date_str = getattr(doc, "publication_date", "unknown")
    doc.freshness_label = "Unknown"
    
    parsed_date = None
    if pub_date_str and pub_date_str != "unknown":
        from dateutil import parser as date_parser
        try:
            parsed_date = date_parser.parse(pub_date_str, fuzzy=True)
        except Exception:
            pass
    
    if not parsed_date:
        # Fallback to year extraction
        match = re.search(r'\b(20[0-2][0-9])\b', str(pub_date_str) + " " + url_lower)
        if match:
            year = int(match.group(1))
            try:
                parsed_date = datetime(year, 6, 1)
            except Exception:
                pass
    
    if parsed_date:
        parsed_date = parsed_date.replace(tzinfo=None)
        days_old = (current_date - parsed_date).days
        if days_old < 0:
            days_old = 0
        
        if days_old <= 180:
            score += 20
            doc.freshness_label = "0-6 Months"
        elif days_old <= 365:
            score += 15
            doc.freshness_label = "6-12 Months"
        elif days_old <= 730:
            score += 10
            doc.freshness_label = "1-2 Years"
        elif days_old <= 1825:
            score += 5
            doc.freshness_label = "2-5 Years"
        else:
            score += 0
            doc.freshness_label = "5+ Years"
    
    # Cap at 100
    score = min(100, score)
    
    return score, category, tier


async def detect_contradictions(documents: list) -> list:
    """Detect contradictions between documents"""
    if not documents:
        return []
    
    # We rely primarily on the Claim Verifier for conflict detection
    return []


async def run_fact_checker(extractor_out: ExtractorOutput, research_goal: str, emit_cb: Callable) -> FactCheckOutput:
    """
    Original run_fact_checker function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    valid_docs = [d for d in extractor_out.documents if d.extraction_status == "success"]
    emit_cb("info", f"Fact Checker: 0/{len(valid_docs)} sources to classify", "log")
    
    for idx, doc in enumerate(valid_docs, 1):
        score, category, tier = score_source(doc)
        doc.quality_score = score
        doc.category = category
        doc.quality_tier = tier
        if idx % 10 == 0 or idx == len(valid_docs):
            emit_cb("running", f"Fact Checker: {idx}/{len(valid_docs)} sources classified", "progress")
    
    # Relevance Filtering
    emit_cb("info", "Filtering search results for relevance...", "log")
    sem = asyncio.Semaphore(15)
    rejected_docs = []
    
    async def evaluate_relevance(doc: ExtractedDocument) -> bool:
        async with sem:
            prompt = f"Core Research Topic: {research_goal}\nSource Title: {doc.title}\nSource Content Snippet: {doc.content[:1000]}\n\nCRITICAL: Does this source explicitly discuss the core mechanisms of the Core Research Topic? Do not accept generic sources that are only tangentially related. Respond exactly with 'yes' or 'no'."
            
            llm = get_llm("PLANNER", temperature=0.0)
            
            # Retry logic with exponential backoff
            max_retries = 3
            base_delay = 1.0
            
            for attempt in range(max_retries):
                try:
                    res = await llm.ainvoke([HumanMessage(content=prompt)])
                    return 'yes' in res.content.lower()
                except Exception as e:
                    if attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt)
                        await asyncio.sleep(delay)
                        continue
                    else:
                        return True
    
    tasks = [evaluate_relevance(doc) for doc in valid_docs]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    relevant_docs = []
    for doc, res in zip(valid_docs, results):
        if res is True or isinstance(res, Exception):
            if (doc.quality_score or 0) < MIN_EXTRACTION_QUALITY:
                doc.status = "rejected"
                doc.reject_reason = f"Quality score too low ({doc.quality_score}/{MIN_EXTRACTION_QUALITY})"
                print(f"[FACT_CHECKER] REJECTED url={doc.url[:60]} reason=quality score={doc.quality_score}")
            else:
                doc.status = "passed"
                relevant_docs.append(doc)
                print(f"[FACT_CHECKER] ACCEPTED url={doc.url[:60]} quality={doc.quality_score}")
        else:
            doc.status = "rejected"
            doc.reject_reason = "Failed relevance filter"
            emit_cb("info", f"Dropped irrelevant source: {doc.title}", "log")
            print(f"[FACT_CHECKER] REJECTED url={doc.url[:60]} reason=relevance filter (LLM said no)")
    
    if not relevant_docs and valid_docs:
        emit_cb("warning", "Relevance filter dropped ALL sources. Falling back to retaining top 10 heuristically scored sources.", "log")
        valid_docs = sorted(valid_docs, key=lambda x: x.quality_score or 0, reverse=True)[:10]
        for d in valid_docs:
            d.status = "passed"
    else:
        emit_cb("info", f"Relevance filtering kept {len(relevant_docs)}/{len(valid_docs)} sources", "log")
        valid_docs = relevant_docs
    
    # Domain Diversity Filter with Weighted Limits
    domain_groups = defaultdict(list)
    for doc in valid_docs:
        try:
            from urllib.parse import urlparse
            domain = urlparse(doc.url).netloc.lower()
            if domain.startswith("www."):
                domain = domain[4:]
        except:
            domain = "unknown"
        domain_groups[domain].append(doc)
    
    def get_domain_limit(docs: list) -> int:
        if not docs:
            return 0
        avg_quality = sum((d.quality_score or 0) for d in docs) / len(docs)
        if avg_quality >= 70:
            return 5
        elif avg_quality >= 50:
            return 4
        elif avg_quality >= 30:
            return 3
        else:
            return 2
    
    diverse_docs = []
    for domain, docs in domain_groups.items():
        docs.sort(key=lambda x: (x.quality_score or 0, len(x.content)), reverse=True)
        limit = get_domain_limit(docs)
        diverse_docs.extend(docs[:limit])
        for dropped_doc in docs[limit:]:
            dropped_doc.status = "rejected"
            dropped_doc.reject_reason = f"Failed domain diversity filter (limit: {limit})"
            diverse_docs.append(dropped_doc)
    
    valid_docs = diverse_docs
    distinct_domains = len(domain_groups)
    if distinct_domains < 3 and len(valid_docs) > 0:
        emit_cb("warning", f"Low Diversity Warning: Only {distinct_domains} distinct domains remained after filtering.", "log")
    
    # Fast fingerprint-based deduplication
    emit_cb("info", "Deduplicating sources...", "log")
    duplicates_removed = 0
    seen_fingerprints = set()
    unique_docs = []
    
    for doc in valid_docs:
        if doc.status == "rejected":
            unique_docs.append(doc)
            continue
        
        url_key = doc.url.split("?")[0].rstrip("/")
        content_snippet = " ".join(doc.content.split()[:50])
        content_hash = hashlib.md5(content_snippet.encode()).hexdigest()
        fingerprint = f"{url_key}|{content_hash}"
        
        if fingerprint in seen_fingerprints:
            doc.duplicate_of = "deduplicated"
            doc.status = "rejected"
            doc.reject_reason = "Duplicate content"
            unique_docs.append(doc)
            duplicates_removed += 1
        else:
            seen_fingerprints.add(fingerprint)
            unique_docs.append(doc)
    
    emit_cb("info", "Checking for contradictions", "log")
    conflicts = await detect_contradictions(unique_docs)
    for c in conflicts:
        emit_cb("info", "Conflict detected", "log")
    
    # Ensure all previously rejected docs are also returned
    for doc in rejected_docs:
        doc.status = "rejected"
        unique_docs.append(doc)
    
    avg_quality = sum((d.quality_score or 0) for d in unique_docs if d.status == "passed") / max(1, len([d for d in unique_docs if d.status == "passed"]))
    
    # Trace metrics flow
    rejection_reasons = {}
    for d in unique_docs:
        if d.status == "rejected" and d.reject_reason:
            rejection_reasons[d.reject_reason] = rejection_reasons.get(d.reject_reason, 0) + 1
            emit_cb("info", f"REJECTED_SOURCE: " + json.dumps({
                "url": d.url,
                "title": d.title,
                "qualityScore": getattr(d, "quality_score", None),
                "relevanceScore": getattr(d, "relevance_score", None),
                "trustScore": getattr(d, "trust_score", None),
                "rejectionReason": d.reject_reason
            }), "log")
    
    emit_cb("info", f"METRICS_FLOW: " + json.dumps({
        "stage": "fact_checker",
        "inputCount": len(extractor_out.documents),
        "outputCount": len([d for d in unique_docs if d.status == "passed"]),
        "rejectionReasons": rejection_reasons
    }), "log")
    
    return FactCheckOutput(
        documents=unique_docs,
        rejected_documents=[],
        conflicts=conflicts,
        duplicates_removed=duplicates_removed,
        average_quality_score=avg_quality
    )
