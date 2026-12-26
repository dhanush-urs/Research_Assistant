from models.schemas import AnalystOutput, EvidenceOutput, FactCheckOutput, ClaimVerificationOutput, Finding

def run_fallback_analyst(evidence_out: EvidenceOutput, fact_check_out: FactCheckOutput, claims_out: ClaimVerificationOutput, emit_cb) -> AnalystOutput:
    emit_cb("info", "Using purely procedural fallback analyst", "log")
    
    ranked_verified = sorted(claims_out.verified_claims, key=lambda x: x.confidence, reverse=True)
    ranked_conflicts = sorted(claims_out.conflicts, key=lambda x: x.confidence, reverse=True)
    
    consensus_matches = [c for c in ranked_verified if c.support_count >= 2][:15]
    conflict_matches = [c for c in ranked_conflicts if c.support_count >= 2][:5]
    
    final_consensus = []
    for c in consensus_matches:
        final_consensus.append(Finding(
            finding=c.claim,
            confidence=c.confidence,
            supporting_sources=c.supporting_sources,
            contradicting_sources=c.contradicting_sources,
            verified_claim_ids=[c.claim_id]
        ))
        
    final_conflicts = []
    for c in conflict_matches:
        final_conflicts.append(Finding(
            finding=c.claim,
            confidence=c.confidence,
            supporting_sources=c.supporting_sources,
            contradicting_sources=c.contradicting_sources,
            verified_claim_ids=[c.claim_id]
        ))
    
    all_confidences = [c.confidence for c in final_consensus] + [c.confidence for c in final_conflicts]
    avg_conf = sum(all_confidences) / len(all_confidences) if all_confidences else 0
    
    trends = ["Unable to compute abstract trends in fallback mode."]
    gaps = ["Further research required due to API quota limits."]
    insights = ["Procedural aggregation applied without advanced LLM synthesis."]
    
    return AnalystOutput(
        consensus_findings=final_consensus,
        conflicting_findings=final_conflicts,
        emerging_trends=trends,
        research_gaps=gaps,
        unique_insights=insights,
        average_confidence=avg_conf
    )
