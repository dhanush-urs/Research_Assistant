import asyncio
import re
from typing import List, Callable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from pydantic import BaseModel
from models.schemas import FactCheckOutput, ClaimExtractionOutput, StructuredClaim
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.0
)

class ClaimsList(BaseModel):
    claims: List[StructuredClaim]

async def extract_claims_from_doc(doc, semaphore: asyncio.Semaphore, emit_cb: Callable) -> List[StructuredClaim]:
    async with semaphore:
        # Pacing
        await asyncio.sleep(0.5)
        
        prompt = f"""Extract high-quality factual claims from this document.
Target: Definitions, Facts, Statistics, Dates, Capabilities, Comparisons, Conclusions.
Rules:
- Be highly specific.
- source_id MUST exactly match: {doc.url}
- Limit to 10 most important claims.

Document Title: {doc.title}
Content: {doc.content[:3000]}
"""
        max_retries = 3
        for attempt in range(max_retries):
            try:
                await asyncio.sleep(2 ** attempt)
                structured_llm = llm.with_structured_output(ClaimsList)
                result = await structured_llm.ainvoke([HumanMessage(content=prompt)])
                return result.claims
            except Exception as e:
                err_str = str(e).lower()
                if "429" in err_str or "quota" in err_str:
                    if attempt < max_retries - 1:
                        continue
                break
                
        # Fallback to Regex / NLP sentence extraction if LLM fails
        sentences = re.split(r'(?<=[.!?])\s+', doc.content)
        fallback_claims = []
        for s in sentences:
            if len(s) > 40 and (any(char.isdigit() for char in s) or "is defined" in s or "can" in s):
                fallback_claims.append(StructuredClaim(
                    claim=s.strip(),
                    subject="Fallback Extraction",
                    value=s.strip()[:50],
                    claim_type="fact",
                    source_id=doc.url
                ))
            if len(fallback_claims) >= 5:
                break
        return fallback_claims

async def run_claim_extractor(fc_out: FactCheckOutput, emit_cb: Callable) -> ClaimExtractionOutput:
    valid_docs = fc_out.documents
    emit_cb("info", f"Extracting claims from {len(valid_docs)} documents...", "log")
    
    semaphore = asyncio.Semaphore(10) # Allows more concurrency if limits permit
    
    tasks = [extract_claims_from_doc(doc, semaphore, emit_cb) for doc in valid_docs]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    all_claims = []
    for res in results:
        if isinstance(res, list):
            all_claims.extend(res)
            
    emit_cb("info", f"Extracted {len(all_claims)} total claims", "log")
    
    return ClaimExtractionOutput(
        claims=all_claims,
        total_extracted=len(all_claims)
    )
