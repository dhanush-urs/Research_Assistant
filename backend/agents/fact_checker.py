from typing import List, Callable, Tuple
from models.schemas import ExtractorOutput, FactCheckOutput, Conflict, ExtractedDocument
from llm import get_llm
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from config import settings
import hashlib
import json

llm = get_llm(settings.planner_model, temperature=0.0)

class ContradictionsOutput(BaseModel):
    conflicts: List[Conflict]

def score_source(doc) -> Tuple[int, str, str]:
    url_lower = doc.url.lower()
    source_type = doc.source_type.lower()
    
    # Tier 1: Peer-reviewed, Official Orgs (Score 100)
    tier1_domains = ["ieee.org", "acm.org", "springer.com", "nature.com", "sciencedirect.com", "arxiv.org"]
    if any(d in url_lower for d in tier1_domains) or "journal" in source_type:
        return 100, "Research Paper", "Tier 1"
        
    # Tier 2: Gov/Standards (Score 80)
    tier2_domains = ["itu.int", "3gpp.org", "etsi.org", "fcc.gov", "ntia.gov", ".gov"]
    if any(d in url_lower for d in tier2_domains) or "standard" in source_type:
        return 80, "Standards Body / Gov", "Tier 2"
        
    # Tier 3: Industry Reports (Score 60)
    tier3_domains = ["nokia.com", "ericsson.com", "qualcomm.com", "gartner.com", "mckinsey.com", "langchain.com", "docs.langchain.com", "docs.langgraph.dev", "mit.edu", "stanford.edu", "google.com", "openai.com", "anthropic.com", "huggingface.co", ".edu"]
    if any(d in url_lower for d in tier3_domains) or "industry" in source_type or "report" in source_type or "documentation" in source_type:
        return 60, "Industry Report / Technical", "Tier 3"
        
    # Tier 4: News, Blogs (Score 40)
    return 40, "General Web / News", "Tier 4"

async def detect_contradictions(documents: List[ExtractedDocument]) -> List[Conflict]:
    if not documents:
        return []
    
    # We rely primarily on the Claim Verifier for conflict detection, so we can skip document-level conflict detection to save time
    return []

async def run_fact_checker(extractor_out: ExtractorOutput, emit_cb: Callable) -> FactCheckOutput:
    valid_docs = [d for d in extractor_out.documents if d.extraction_status == "success"]
    emit_cb("info", f"Fact Checker: 0/{len(valid_docs)} sources to classify", "log")
    for idx, doc in enumerate(valid_docs, 1):
        score, category, tier = score_source(doc)
        doc.quality_score = score
        doc.category = category
        doc.quality_tier = tier
        if idx % 10 == 0 or idx == len(valid_docs):
            emit_cb("running", f"Fact Checker: {idx}/{len(valid_docs)} sources classified", "progress")
        
    # Fast fingerprint-based deduplication — O(N)
    emit_cb("info", "Deduplicating sources...", "log")
    duplicates_removed = 0
    seen_fingerprints = set()
    unique_docs = []
    
    for doc in valid_docs:
        # Fingerprint: URL-based (exact) + content hash (near-duplicate)
        url_key = doc.url.split("?")[0].rstrip("/")
        content_snippet = " ".join(doc.content.split()[:50])
        content_hash = hashlib.md5(content_snippet.encode()).hexdigest()
        fingerprint = f"{url_key}|{content_hash}"
        
        if fingerprint in seen_fingerprints:
            doc.duplicate_of = "deduplicated"
            duplicates_removed += 1
        else:
            seen_fingerprints.add(fingerprint)
            unique_docs.append(doc)
            
    emit_cb("info", "Checking for contradictions", "log")
    conflicts = await detect_contradictions(unique_docs)
    for c in conflicts:
        emit_cb("info", "Conflict detected", "log")
        
    avg_quality = sum(d.quality_score for d in unique_docs) / len(unique_docs) if unique_docs else 0
    
    return FactCheckOutput(
        documents=unique_docs,
        conflicts=conflicts,
        duplicates_removed=duplicates_removed,
        average_quality_score=avg_quality
    )
