import asyncio
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from models.schemas import AnalystLLMOutput, AnalystOutput, EvidenceOutput, FactCheckOutput, ClaimVerificationOutput, Finding
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.3
)

async def run_analyst(evidence_out: EvidenceOutput, fact_check_out: FactCheckOutput, claims_out: ClaimVerificationOutput, emit_cb) -> AnalystOutput:
    ranked_verified = sorted(claims_out.verified_claims, key=lambda x: x.confidence, reverse=True)
    ranked_conflicts = sorted(claims_out.conflicts, key=lambda x: x.confidence, reverse=True)
    
    batch_size = 30
    batches = [ranked_verified[i:i + batch_size] for i in range(0, len(ranked_verified), batch_size)]
    
    if not batches:
        batches = [[]]
        
    emit_cb("info", f"Analyzing {len(ranked_verified)} verified claims across {len(batches)} batches", "log")
    
    all_consensus_outputs = []
    all_conflict_outputs = []
    all_trends = []
    all_gaps = []
    all_insights = []
    
    structured_llm = llm.with_structured_output(AnalystLLMOutput)
    
    for i, batch in enumerate(batches):
        verified_context = "\n".join([f"[{c.claim_id}] [Conf: {c.confidence}%] {c.claim} (Supports: {c.support_count})" for c in batch])
        conflicts_context = "\n".join([f"[{c.claim_id}] [Conf: {c.confidence}%] {c.claim} (Contradicts: {c.contradiction_count})" for c in ranked_conflicts[:15]])
        
        prompt = f"""You are a research analyst. Synthesize the following structured evidence into findings.
Rules:
- Generate consensus_findings and conflicting_findings.
- EVERY finding must be backed by evidence. You MUST provide the `verified_claim_ids` that support each finding.
- Do not duplicate findings.

Batch {i+1}/{len(batches)} Verified Claims:
{verified_context if verified_context else "None"}

Top Conflicts:
{conflicts_context if conflicts_context else "None"}
"""
        max_retries = 3
        for attempt in range(max_retries):
            try:
                await asyncio.sleep(2 ** attempt)
                result = await structured_llm.ainvoke(prompt)
                all_consensus_outputs.extend(result.consensus_findings)
                all_conflict_outputs.extend(result.conflicting_findings)
                all_trends.extend(result.emerging_trends)
                all_gaps.extend(result.research_gaps)
                all_insights.extend(result.unique_insights)
                break
            except Exception as e:
                err_str = str(e).lower()
                if "429" in err_str or "quota" in err_str:
                    if attempt < max_retries - 1:
                        emit_cb("info", f"Rate limit hit for analyst batch {i+1}, retrying...", "log")
                        continue
                emit_cb("error", f"LLM Quota Exceeded on batch {i+1}. Keeping partial results.", "log")
                break
                
    claim_dict = {c.claim_id: c for c in ranked_verified + ranked_conflicts}
    
    final_consensus = []
    final_conflicts = []
    
    def process_findings(outputs, target_list):
        for out in outputs:
            supports = set()
            contradicts = set()
            sum_conf = 0
            count = 0
            
            valid_claim_ids = []
            
            for cid in out.verified_claim_ids:
                if cid in claim_dict:
                    c = claim_dict[cid]
                    if c.support_count >= 2:
                        valid_claim_ids.append(cid)
                        supports.update(c.supporting_sources)
                        contradicts.update(c.contradicting_sources)
                        sum_conf += c.confidence
                        count += 1
                        
            if count > 0:
                confidence = sum_conf // count
                target_list.append(Finding(
                    finding=out.finding,
                    confidence=confidence,
                    supporting_sources=list(supports),
                    contradicting_sources=list(contradicts),
                    verified_claim_ids=valid_claim_ids
                ))
                
    process_findings(all_consensus_outputs, final_consensus)
    process_findings(all_conflict_outputs, final_conflicts)
    
    all_confidences = [f.confidence for f in final_consensus] + [f.confidence for f in final_conflicts]
    avg_conf = sum(all_confidences) / len(all_confidences) if all_confidences else 0
    
    trends = list(set(all_trends))
    gaps = list(set(all_gaps))
    insights = list(set(all_insights))
    
    emit_cb("info", f"Analyst generated {len(final_consensus)} backed findings", "log")
    
    if len(final_consensus) == 0:
        emit_cb("info", "No findings generated, falling back to procedural generation.", "log")
        from agents.fallback_analyst import run_fallback_analyst
        return run_fallback_analyst(evidence_out, fact_check_out, claims_out, emit_cb)
    
    return AnalystOutput(
        consensus_findings=final_consensus,
        conflicting_findings=final_conflicts,
        emerging_trends=trends,
        research_gaps=gaps,
        unique_insights=insights,
        average_confidence=avg_conf
    )
