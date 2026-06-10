from typing import List, Callable, Tuple
from models.schemas import ExtractorOutput, FactCheckOutput, Conflict, ExtractedDocument
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from config import settings
from difflib import SequenceMatcher

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.0
)

class ContradictionsOutput(BaseModel):
    conflicts: List[Conflict]

def score_source(doc) -> Tuple[int, str]:
    url_lower = doc.url.lower()
    source_type = doc.source_type.lower()
    
    # Domain Registry
    if "github.com" in url_lower: return 100, "Official Repository"
    if "arxiv.org" in url_lower: return 95, "Research Paper"
    if "ieee.org" in url_lower: return 95, "Research Paper"
    if "acm.org" in url_lower: return 95, "Research Paper"
    if "mit.edu" in url_lower: return 95, "University"
    if "stanford.edu" in url_lower: return 95, "University"
    if "google.com" in url_lower: return 100, "Major Tech Company"
    if "openai.com" in url_lower: return 100, "Major Tech Company"
    if "anthropic.com" in url_lower: return 100, "Major Tech Company"
    if "langchain.com" in url_lower: return 100, "Official Documentation"
    if "roboflow.com" in url_lower: return 90, "Technical Blog"
    if "huggingface.co" in url_lower: return 100, "Official Documentation"
    if "analyticsvidhya.com" in url_lower: return 80, "Technical Blog"
    if "geeksforgeeks.org" in url_lower: return 75, "Community Forum"
    
    if "docs" in url_lower or "documentation" in source_type: return 100, "Official Documentation"
    if ".gov" in url_lower: return 100, "Government"
    if ".edu" in url_lower or "university" in url_lower: return 95, "University"
    if "news" in source_type or "nytimes" in url_lower or "reuters" in url_lower: return 85, "Major News"
    if "technical" in source_type or "dev" in source_type: return 70, "Technical Blog"
    if "forum" in source_type or "reddit" in url_lower or "stackoverflow" in url_lower: return 50, "Community Forum"
    if "blog" in source_type or "medium.com" in url_lower or "personal" in source_type: return 40, "Personal Blog"
    
    return 20, "Unknown"

async def detect_contradictions(documents: List[ExtractedDocument]) -> List[Conflict]:
    if not documents:
        return []
    
    # Fast path: we don't need to contradiction-check if we are going to do it later in claim_verifier anyway.
    # But since it's in the architecture, let's keep a simplified version or skip if there are too many documents.
    if len(documents) > 20:
        documents = documents[:20]
        
    context = "\n\n---\n\n".join([f"Source: {doc.url}\nContent Snippet: {doc.content[:1000]}" for doc in documents])
    
    prompt = f"""You are a fact checking agent. Review the following snippets from different sources and detect ANY conflicting claims (e.g., disagreeing numbers, dates, or facts).
Only output genuine conflicts. If there are none, output an empty list.

Sources:
{context}
"""
    structured_llm = llm.with_structured_output(ContradictionsOutput)
    try:
        result = await structured_llm.ainvoke([HumanMessage(content=prompt)])
        return result.conflicts
    except Exception:
        return []

async def run_fact_checker(extractor_out: ExtractorOutput, emit_cb: Callable) -> FactCheckOutput:
    emit_cb("info", "Scoring sources", "log")
    
    valid_docs = [d for d in extractor_out.documents if d.extraction_status == "success"]
    
    for doc in valid_docs:
        score, category = score_source(doc)
        doc.quality_score = score
        doc.category = category
        emit_cb("info", f"Classified {category} ({score})", "log")
        
    emit_cb("info", "Checking for duplicates", "log")
    duplicates_removed = 0
    unique_docs = []
    
    for doc in valid_docs:
        is_duplicate = False
        for u_doc in unique_docs:
            if SequenceMatcher(None, doc.content[:1000], u_doc.content[:1000]).ratio() > 0.85:
                doc.duplicate_of = u_doc.url
                is_duplicate = True
                duplicates_removed += 1
                emit_cb("info", "Duplicate article detected", "log")
                break
        if not is_duplicate:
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
