from typing import Callable, List
from models.schemas import FactCheckOutput, ClaimExtractionOutput, ClaimVerificationOutput, EvidenceMatch
import re

def similarity(c1: str, c2: str) -> bool:
    s1 = set(c1.lower().split())
    s2 = set(c2.lower().split())
    if not s1 or not s2:
        return False
    inter = s1.intersection(s2)
    return len(inter) / max(len(s1), len(s2)) > 0.4

def detect_conflict(c1: str, c2: str) -> bool:
    c1_lower = c1.lower()
    c2_lower = c2.lower()
    
    nums1 = set(re.findall(r'\d+', c1_lower))
    nums2 = set(re.findall(r'\d+', c2_lower))
    if nums1 and nums2 and nums1 != nums2:
        if similarity(c1, c2):
            return True
            
    negations = {'not', 'never', 'cannot', "can't", "won't", 'false', 'none'}
    n1 = set(c1_lower.split()).intersection(negations)
    n2 = set(c2_lower.split()).intersection(negations)
    if (n1 and not n2) or (n2 and not n1):
        if similarity(c1, c2):
            return True
            
    return False

async def run_claim_verifier(fc_out: FactCheckOutput, claims_out: ClaimExtractionOutput, emit_cb: Callable) -> ClaimVerificationOutput:
    emit_cb("info", "Verifying claims across sources", "log")
    
    clusters = []
    total_extracted = claims_out.total_extracted
    total_rejected = 0
    
    doc_map = {d.url: d for d in fc_out.documents}
    
    all_claims = claims_out.claims

    for claim_obj in all_claims:
        claim_str = claim_obj.claim
        doc = doc_map.get(claim_obj.source_id)
        if not doc:
            continue
            
        matched = False
        for cluster in clusters:
            if similarity(claim_str, cluster['canonical']):
                if detect_conflict(claim_str, cluster['canonical']):
                    cluster['contradicting_sources'].append(doc)
                else:
                    cluster['supporting_sources'].append(doc)
                matched = True
                break
                
        if not matched:
            clusters.append({
                'canonical': claim_str,
                'supporting_sources': [doc],
                'contradicting_sources': []
            })
            
    verified = []
    conflicts = []
    
    total_docs_in_corpus = len(fc_out.documents) if fc_out.documents else 1

    for cluster in clusters:
        supports = cluster['supporting_sources']
        contradicts = cluster['contradicting_sources']
        
        sup_urls = list(set([s.url for s in supports]))
        con_urls = list(set([s.url for s in contradicts]))
        
        support_count = len(sup_urls)
        contradiction_count = len(con_urls)
        
        if not supports:
            continue
            
        avg_quality = sum([s.quality_score for s in supports]) / len(supports)
        
        total_sources_discussing = support_count + contradiction_count
        agreement_rate = (support_count / total_sources_discussing) * 100 if total_sources_discussing > 0 else 100
        
        source_count_factor = (support_count / total_docs_in_corpus) * 100
        
        contradiction_penalty = contradiction_count * 20
        
        confidence = (avg_quality * 0.4) + (agreement_rate * 0.4) + (source_count_factor * 0.2) - contradiction_penalty
        
        confidence = min(max(int(confidence), 0), 100)
        
        # Phase 6 Confidence Rules
        if support_count < 2 and confidence > 60:
            confidence = 60
        if avg_quality < 50 and confidence > 50:
            confidence = 50
            
        match = EvidenceMatch(
            claim=cluster['canonical'],
            supporting_sources=sup_urls,
            contradicting_sources=con_urls,
            support_count=support_count,
            contradiction_count=contradiction_count,
            confidence=confidence
        )
        
        if contradiction_count > 0:
            conflicts.append(match)
            total_rejected += 1
        else:
            if support_count > 1 or avg_quality >= 80:
                verified.append(match)
            else:
                total_rejected += 1
            
    emit_cb("info", f"Verified {len(verified)} claims", "log")
    if conflicts:
        emit_cb("info", f"Found {len(conflicts)} conflicts", "log")
        
    return ClaimVerificationOutput(
        verified_claims=verified,
        conflicts=conflicts,
        total_rejected=total_rejected
    )
