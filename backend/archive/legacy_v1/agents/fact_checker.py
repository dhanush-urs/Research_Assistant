from typing import List, Callable, Tuple
from models.schemas import ExtractorOutput, FactCheckOutput, Conflict, ExtractedDocument
from llm import get_llm
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from config import settings
import hashlib
import json

llm = get_llm("PLANNER", temperature=0.0)

MIN_EXTRACTION_QUALITY = 20

class ContradictionsOutput(BaseModel):
    conflicts: List[Conflict]

import re
import datetime

def score_source(doc) -> Tuple[int, str, str]:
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
    current_date = datetime.datetime.now()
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
                parsed_date = datetime.datetime(year, 6, 1) # Assume mid-year
            except Exception:
                pass

    if parsed_date:
        days_old = (current_date - parsed_date).days
        if days_old < 0:
            days_old = 0
            
        if days_old <= 180: # 0-6 months
            score += 20
            doc.freshness_label = "0-6 Months"
        elif days_old <= 365: # 6-12 months
            score += 15
            doc.freshness_label = "6-12 Months"
        elif days_old <= 730: # 1-2 years
            score += 10
            doc.freshness_label = "1-2 Years"
        elif days_old <= 1825: # 2-5 years
            score += 5
            doc.freshness_label = "2-5 Years"
        else: # 5+ years
            score += 0
            doc.freshness_label = "5+ Years"
            
    # Cap at 100
    score = min(100, score)
    
    return score, category, tier

async def detect_contradictions(documents: List[ExtractedDocument]) -> List[Conflict]:
    if not documents:
        return []
    
    # We rely primarily on the Claim Verifier for conflict detection, so we can skip document-level conflict detection to save time
    return []

import asyncio

async def run_fact_checker(extractor_out: ExtractorOutput, research_goal: str, emit_cb: Callable) -> FactCheckOutput:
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
            
            # Retry logic with exponential backoff
            max_retries = 3
            base_delay = 1.0
            
            for attempt in range(max_retries):
                try:
                    res = await llm.ainvoke([HumanMessage(content=prompt)])
                    return 'yes' in res.content.lower()
                except Exception as e:
                    if attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt)  # Exponential backoff: 1s, 2s, 4s
                        await asyncio.sleep(delay)
                        continue
                    else:
                        # All retries exhausted, fail open to prevent data loss
                        return True
                
    tasks = [evaluate_relevance(doc) for doc in valid_docs]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    relevant_docs = []
    for doc, res in zip(valid_docs, results):
        if res is True or isinstance(res, Exception):
            if (doc.quality_score or 0) < MIN_EXTRACTION_QUALITY:
                doc.status = "rejected"
                doc.reject_reason = f"Quality score too low ({doc.quality_score}/{MIN_EXTRACTION_QUALITY})"
            else:
                doc.status = "passed"
                relevant_docs.append(doc)
        else:
            doc.status = "rejected"
            doc.reject_reason = "Failed relevance filter"
            emit_cb("info", f"Dropped irrelevant source: {doc.title}", "log")
            
    if not relevant_docs and valid_docs:
        emit_cb("warning", "Relevance filter dropped ALL sources. Falling back to retaining top 10 heuristically scored sources.", "log")
        valid_docs = sorted(valid_docs, key=lambda x: x.quality_score or 0, reverse=True)[:10]
        for d in valid_docs: d.status = "passed"
    else:
        emit_cb("info", f"Relevance filtering kept {len(relevant_docs)}/{len(valid_docs)} sources", "log")
        valid_docs = relevant_docs
        
    # Domain Diversity Filter with Weighted Limits
    from collections import defaultdict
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
        
    # Calculate domain quality tier to determine limit
    def get_domain_limit(docs: list) -> int:
        if not docs:
            return 0
        avg_quality = sum((d.quality_score or 0) for d in docs) / len(docs)
        # Higher quality domains get more slots
        if avg_quality >= 70:
            return 5  # Tier 1-2 domains: up to 5 docs
        elif avg_quality >= 50:
            return 4  # Tier 3 domains: up to 4 docs
        elif avg_quality >= 30:
            return 3  # Tier 4 domains: up to 3 docs
        else:
            return 2  # Tier 5 domains: up to 2 docs
    
    diverse_docs = []
    for domain, docs in domain_groups.items():
        # Sort by quality score (descending), then length (descending)
        docs.sort(key=lambda x: (x.quality_score or 0, len(x.content)), reverse=True)
        limit = get_domain_limit(docs)
        diverse_docs.extend(docs[:limit])
        for dropped_doc in docs[limit:]:
            dropped_doc.status = "rejected"
            dropped_doc.reject_reason = f"Failed domain diversity filter (limit: {limit})"
            diverse_docs.append(dropped_doc) # Keep them in the list so they aren't lost
        
    valid_docs = diverse_docs
    distinct_domains = len(domain_groups)
    if distinct_domains < 3 and len(valid_docs) > 0:
        emit_cb("warning", f"Low Diversity Warning: Only {distinct_domains} distinct domains remained after filtering.", "log")
        
    # Fast fingerprint-based deduplication — O(N)
    emit_cb("info", "Deduplicating sources...", "log")
    duplicates_removed = 0
    seen_fingerprints = set()
    unique_docs = []
    
    for doc in valid_docs:
        if doc.status == "rejected":
            unique_docs.append(doc)
            continue
            
        # Fingerprint: URL-based (exact) + content hash (near-duplicate)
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
        
    # Ensure all previously rejected docs are also returned to keep registry intact
    for doc in rejected_docs:
        doc.status = "rejected"
        unique_docs.append(doc)

    avg_quality = sum((d.quality_score or 0) for d in unique_docs if d.status == "passed") / max(1, len([d for d in unique_docs if d.status == "passed"]))
    
    # Trace metrics flow
    import json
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
        rejected_documents=[], # Deprecated, now embedded in documents array
        conflicts=conflicts,
        duplicates_removed=duplicates_removed,
        average_quality_score=avg_quality
    )
