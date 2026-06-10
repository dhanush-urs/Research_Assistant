import asyncio
import re
from typing import List, Callable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from models.schemas import FactCheckOutput, ClaimVerificationOutput, CompressedDocument, EvidenceOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.0
)

class SummaryResult(BaseModel):
    summary: str

async def compress_document(doc, verified_claims: list, semaphore: asyncio.Semaphore, emit_cb: Callable) -> CompressedDocument:
    async with semaphore:
        await asyncio.sleep(0.5)
        
        # Hybrid Approach
        # 1. Inject verified claims linked to this document
        linked_claims = [c.claim for c in verified_claims if doc.url in c.supporting_sources]
        
        # 2. Rule-based & keyword sentence extraction
        sentences = re.split(r'(?<=[.!?])\s+', doc.content)
        extracted_sentences = []
        for s in sentences:
            if len(s) > 40 and (any(char.isdigit() for s in s) or "is defined" in s or "can" in s):
                extracted_sentences.append(s.strip())
            if len(extracted_sentences) >= 5:
                break
                
        base_summary = "Verified Claims in Document:\n- " + "\n- ".join(linked_claims[:5]) if linked_claims else "No verified claims found."
        base_summary += "\n\nKey Sentences:\n- " + "\n- ".join(extracted_sentences)
        
        # 3. LLM Summarization only if necessary
        # We'll use it to synthesize if the document is very long, but since we want to reduce dependency,
        # we can just use the base_summary directly as it contains the facts. 
        # But to satisfy the requirement "LLM summarization only when necessary":
        if not linked_claims and not extracted_sentences:
            prompt = f"""Summarize the following document into a concise factual paragraph (max 100 words).
Title: {doc.title}
Content: {doc.content[:3000]}"""
            try:
                structured_llm = llm.with_structured_output(SummaryResult)
                res = await structured_llm.ainvoke([HumanMessage(content=prompt)])
                base_summary = res.summary
            except Exception:
                base_summary = doc.content[:500] + "..."
                
        emit_cb("info", f"Compressed {doc.title[:30]}...", "log")
        return CompressedDocument(
            title=doc.title,
            url=doc.url,
            quality_score=doc.quality_score or 20,
            category=getattr(doc, 'category', "Unknown"),
            summary=base_summary
        )

async def run_evidence_compressor(fc_out: FactCheckOutput, claims_out: ClaimVerificationOutput, emit_cb: Callable) -> EvidenceOutput:
    valid_docs = fc_out.documents
    emit_cb("info", f"Starting compression of {len(valid_docs)} documents", "log")
    
    semaphore = asyncio.Semaphore(5)
    
    tasks = [compress_document(doc, claims_out.verified_claims, semaphore, emit_cb) for doc in valid_docs]
    compressed_docs = await asyncio.gather(*tasks)
    
    original_words = sum(len(d.content.split()) for d in valid_docs)
    words_compressed = sum(len(d.summary.split()) for d in compressed_docs)
    ratio = (1 - (words_compressed / original_words)) * 100 if original_words > 0 else 0
    
    emit_cb("info", f"Compression complete: {words_compressed} words (ratio: {int(ratio)}%)", "log")
    
    return EvidenceOutput(
        documents=compressed_docs,
        words_compressed=words_compressed,
        original_words=original_words,
        compression_ratio=ratio
    )
