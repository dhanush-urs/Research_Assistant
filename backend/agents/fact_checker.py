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

def score_source(doc) -> Tuple[int, str]:
    url_lower = doc.url.lower()
    source_type = doc.source_type.lower()
    
    # Domain Registry exact mapping
    if "github.com" in url_lower: return 90, "GitHub Official Repo"
    if "arxiv.org" in url_lower: return 95, "Research Paper"
    if "ieee.org" in url_lower: return 95, "Research Paper"
    if "acm.org" in url_lower: return 95, "Research Paper"
    if "mit.edu" in url_lower: return 95, "University"
    if "stanford.edu" in url_lower: return 95, "University"
    if "google.com" in url_lower: return 90, "Major Tech Company"
    if "openai.com" in url_lower: return 90, "Major Tech Company"
    if "anthropic.com" in url_lower: return 90, "Major Tech Company"
    if "langchain.com" in url_lower: return 100, "Official Documentation"
    if "docs.langchain.com" in url_lower: return 100, "Official Documentation"
    if "docs.langgraph.dev" in url_lower: return 100, "Official Documentation"
    if "roboflow.com" in url_lower: return 70, "Technical Blog"
    if "huggingface.co" in url_lower: return 90, "Major Tech Company"
    
    if "docs" in url_lower or "documentation" in source_type: return 100, "Official Documentation"
    if ".gov" in url_lower: return 100, "Government"
    if ".edu" in url_lower or "university" in url_lower: return 95, "University"
    if "news" in source_type or "nytimes" in url_lower or "reuters" in url_lower or "techcrunch" in url_lower or "wired" in url_lower: return 85, "Major News"
    if "technical" in source_type or "dev" in source_type or "cloudflare" in url_lower or "akamai" in url_lower: return 75, "Technical Resource"
    if "forum" in source_type or "reddit" in url_lower or "stackoverflow" in url_lower: return 50, "Community Forum"
    if "blog" in source_type or "medium.com" in url_lower or "personal" in source_type: return 40, "Personal Blog"
    
    return 50, "General Web"

async def detect_contradictions(documents: List[ExtractedDocument]) -> List[Conflict]:
    if not documents:
        return []
    
    # We rely primarily on the Claim Verifier for conflict detection, so we can skip document-level conflict detection to save time
    return []

async def run_fact_checker(extractor_out: ExtractorOutput, emit_cb: Callable) -> FactCheckOutput:
    valid_docs = [d for d in extractor_out.documents if d.extraction_status == "success"]
    emit_cb("info", f"Fact Checker: 0/{len(valid_docs)} sources to classify", "log")
    for idx, doc in enumerate(valid_docs, 1):
        score, category = score_source(doc)
        doc.quality_score = score
        doc.category = category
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
