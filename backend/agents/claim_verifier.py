from typing import Callable, List, Dict
from models.schemas import FactCheckOutput, ClaimExtractionOutput, ClaimVerificationOutput, EvidenceMatch
import re

def similarity(c1: str, c2: str) -> float:
    s1 = set(c1.lower().split())
    s2 = set(c2.lower().split())
    if not s1 or not s2:
        return 0.0
    inter = s1.intersection(s2)
    return len(inter) / max(len(s1), len(s2))

def detect_conflict(c1: str, c2: str) -> bool:
    c1_lower = c1.lower()
    c2_lower = c2.lower()
    
    nums1 = set(re.findall(r'\d+', c1_lower))
    nums2 = set(re.findall(r'\d+', c2_lower))
    if nums1 and nums2 and nums1 != nums2:
        if similarity(c1, c2) > 0.4:
            return True
            
    negations = {'not', 'never', 'cannot', "can't", "won't", 'false', 'none'}
    n1 = set(c1_lower.split()).intersection(negations)
    n2 = set(c2_lower.split()).intersection(negations)
    if (n1 and not n2) or (n2 and not n1):
        if similarity(c1, c2) > 0.4:
            return True
            
    return False


async def run_claim_verifier(fc_out: FactCheckOutput, claims_out: ClaimExtractionOutput, emit_cb: Callable) -> ClaimVerificationOutput:
    all_claims = claims_out.claims
    total = len(all_claims)
    emit_cb("running", f"Claim Verifier: 0/{total} claims deduplicated", "progress")
    
    doc_map = {d.url: d for d in fc_out.documents}
    
    # ------------------------------------------------------------------
    # Phase 5: Claim Deduplication — O(N) indexed pass.
    # Build a deduplicated canonical claim map before building clusters.
    # Two claims are "same" if Jaccard similarity > 0.6.
    # We merge supporting sources into the first occurrence.
    # ------------------------------------------------------------------
    dedup_map: Dict[str, dict] = {}  # canonical_text -> {sources, conflicts}
    dedup_index: List[str] = []       # ordered list of canonical keys (for fast search)
    
    DEDUP_THRESHOLD = 0.60
    processed = 0
    
    for claim_obj in all_claims:
        claim_str = claim_obj.claim
        doc = doc_map.get(claim_obj.source_id)
        if not doc:
            continue
            
        # Fast exact match first
        if claim_str in dedup_map:
            dedup_map[claim_str]['supporting'].append(doc)
        else:
            # Similarity pass — O(N) over current canonical set
            matched_key = None
            best_score = 0.0
            for key in dedup_index:
                score = similarity(claim_str, key)
                if score > best_score:
                    best_score = score
                    matched_key = key
                    
            if matched_key and best_score >= DEDUP_THRESHOLD:
                if detect_conflict(claim_str, matched_key):
                    dedup_map[matched_key]['contradicting'].append(doc)
                else:
                    dedup_map[matched_key]['supporting'].append(doc)
            else:
                dedup_map[claim_str] = {'supporting': [doc], 'contradicting': []}
                dedup_index.append(claim_str)
                
        processed += 1
        if processed % 20 == 0 or processed == total:
            emit_cb("running", f"Claim Verifier: {processed}/{total} claims deduplicated", "progress")
    
    emit_cb("info", f"Deduplication: {total} claims → {len(dedup_index)} unique canonical claims", "log")
    
    # ------------------------------------------------------------------
    # Build EvidenceMatch objects from the deduplicated clusters
    # ------------------------------------------------------------------
    verified = []
    conflicts = []
    total_rejected = 0
    
    total_docs_in_corpus = len(fc_out.documents) if fc_out.documents else 1

    for canonical, cluster in dedup_map.items():
        supports = cluster['supporting']
        contradicts = cluster['contradicting']
        
        sup_urls = list(set(s.url for s in supports))
        con_urls = list(set(s.url for s in contradicts))
        
        support_count = len(sup_urls)
        contradiction_count = len(con_urls)
        
        if not supports:
            total_rejected += 1
            continue
            
        avg_quality = sum(s.quality_score for s in supports) / len(supports) if supports else 0
        total_sources_discussing = support_count + contradiction_count
        agreement_rate = (support_count / total_sources_discussing) * 100 if total_sources_discussing > 0 else 0
        source_count_factor = (support_count / total_docs_in_corpus) * 100
        contradiction_penalty = contradiction_count * 20
        
        confidence = (avg_quality * 0.4) + (agreement_rate * 0.4) + (source_count_factor * 0.2) - contradiction_penalty
        confidence = min(max(int(confidence), 0), 100)
        
        match = EvidenceMatch(
            claim=canonical,
            supporting_sources=sup_urls,
            contradicting_sources=con_urls,
            support_count=support_count,
            contradiction_count=contradiction_count,
            confidence=confidence
        )
        
        if contradiction_count > 0:
            conflicts.append(match)
        else:
            verified.append(match)
            
    emit_cb("info", f"Verified {len(verified)} unique claims | {len(conflicts)} conflicts detected | {total_rejected} rejected", "log")
        
    return ClaimVerificationOutput(
        verified_claims=verified,
        conflicts=conflicts,
        total_rejected=total_rejected
    )
