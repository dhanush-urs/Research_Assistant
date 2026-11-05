import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.cluster import AgglomerativeClustering
from typing import Callable, List, Dict
from models.schemas import FactCheckOutput, ClaimExtractionOutput, ClaimVerificationOutput, EvidenceMatch
import re

# Load small, fast local embedding model for semantic verification
embedder = SentenceTransformer('all-MiniLM-L6-v2')

def similarity(c1: str, c2: str) -> float:
    # Retained ONLY for conflict detection fallback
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
    emit_cb("running", f"Claim Verifier: Semantic deduplication of {total} claims...", "progress")
    
    doc_map = {d.url: d for d in fc_out.documents}
    
    if total == 0:
        return ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0)

    # 1. Filter valid docs
    claim_strs = []
    valid_claims = []
    for claim_obj in all_claims:
        doc = doc_map.get(claim_obj.source_id)
        if not doc:
            continue
        claim_str = getattr(claim_obj, "atomic_statement", getattr(claim_obj, "claim", ""))
        claim_strs.append(claim_str)
        valid_claims.append((claim_obj, doc))

    if not valid_claims:
        return ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=total)

    emit_cb("running", f"Claim Verifier: Embedding {len(valid_claims)} claims into semantic vector space...", "progress")
    
    # 2. Embed all claims (O(1) batch API call, extremely fast)
    embeddings = embedder.encode(claim_strs)

    # 3. Cluster using Cosine Distance
    # distance_threshold=0.30 means minimum cosine similarity ~0.70 to cluster
    clusterer = AgglomerativeClustering(
        n_clusters=None,
        distance_threshold=0.30,
        metric='cosine',
        linkage='average'
    )
    cluster_labels = clusterer.fit_predict(embeddings)
    
    # 4. Build deductive map
    dedup_map: Dict[str, dict] = {}
    dedup_index: List[str] = []
    cluster_to_canonical = {}
    
    for i, label in enumerate(cluster_labels):
        claim_obj, doc = valid_claims[i]
        claim_str = claim_strs[i]
        
        if label not in cluster_to_canonical:
            cluster_to_canonical[label] = claim_str
            dedup_map[claim_str] = {'supporting': [doc], 'contradicting': []}
            dedup_index.append(claim_str)
        else:
            canonical_str = cluster_to_canonical[label]
            if detect_conflict(claim_str, canonical_str):
                dedup_map[canonical_str]['contradicting'].append(doc)
            else:
                dedup_map[canonical_str]['supporting'].append(doc)

    emit_cb("info", f"Vector Verification: {len(valid_claims)} claims clustered into {len(dedup_index)} canonical claims", "log")
    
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
            
        scores = [getattr(s, "quality_score", 0) for s in supports]
        base_score = max(scores) if scores else 0
        bonus = (sum(scores) - base_score) * 0.15 if scores else 0
        avg_quality = min(100.0, base_score + bonus)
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
