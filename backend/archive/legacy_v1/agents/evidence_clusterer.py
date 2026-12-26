"""
Evidence Clusterer — groups semantically related verified claims into
coherent topic clusters with aggregated evidence strength, contradiction
detection, and ranking.

No LLM call is needed — pure algorithmic. This stage sits between the
Evidence Compressor and the Analyst and converts 91 individual claims into
10-30 rich, multi-source consensus groups.
"""

import re
from typing import List, Callable
from models.schemas import (
    ClaimVerificationOutput,
    EvidenceOutput,
    ClusterGroup,
    ClusteredEvidenceOutput,
    EvidenceMatch,
    make_claim_slug,
)
from urllib.parse import urlparse


# ---------------------------------------------------------------------------
# Similarity helpers (bag-of-words Jaccard, tuned for subject matching)
# ---------------------------------------------------------------------------

STOP_WORDS = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "of", "in", "on", "at",
    "to", "for", "with", "by", "from", "that", "this", "it", "its",
    "and", "or", "but", "not", "as", "so", "than", "then", "when",
    "which", "who", "what", "where", "how", "all", "also", "more",
}


def tokenize(text: str) -> set:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return {t for t in tokens if t not in STOP_WORDS and len(t) > 2}


def subject_similarity(s1: str, s2: str) -> float:
    t1, t2 = tokenize(s1), tokenize(s2)
    if not t1 or not t2:
        return 0.0
    inter = t1 & t2
    union = t1 | t2
    return len(inter) / len(union)


def claim_similarity(c1: str, c2: str) -> float:
    t1, t2 = tokenize(c1), tokenize(c2)
    if not t1 or not t2:
        return 0.0
    inter = t1 & t2
    union = t1 | t2
    return len(inter) / len(union)


# ---------------------------------------------------------------------------
# Domain extraction
# ---------------------------------------------------------------------------

def get_domain(url: str) -> str:
    try:
        return urlparse(url).netloc.replace("www.", "")
    except Exception:
        return url


# ---------------------------------------------------------------------------
# Clustering
# ---------------------------------------------------------------------------

SUBJECT_SIM_THRESHOLD = 0.35   # merge clusters with similar subjects
CLAIM_SIM_THRESHOLD = 0.30     # also merge if the claim texts are similar


def build_clusters(
    verified_claims: List[EvidenceMatch],
    conflict_claims: List[EvidenceMatch],
    subject_map: dict,          # claim_id → subject string (from StructuredClaim)
) -> List[dict]:
    """
    Group EvidenceMatch objects into topic clusters.

    Uses subject similarity (from extracted StructuredClaim.subject) as the
    primary grouping key, and claim text similarity as a fallback.

    Returns a list of raw cluster dicts for further processing.
    """
    raw_clusters: List[dict] = []

    def find_or_create_cluster(em: EvidenceMatch, is_conflict: bool) -> int:
        subject = subject_map.get(em.claim_id, em.claim[:50])
        claim_text = em.claim

        best_idx = -1
        best_score = 0.0

        for i, cl in enumerate(raw_clusters):
            ss = subject_similarity(subject, cl["subject"])
            cs = claim_similarity(claim_text, cl["representative_claim"])
            score = max(ss, cs)
            if score > best_score:
                best_score = score
                best_idx = i

        if best_score >= SUBJECT_SIM_THRESHOLD and best_idx >= 0:
            return best_idx

        # New cluster
        raw_clusters.append({
            "subject": subject,
            "representative_claim": claim_text,
            "representative_em": em,
            "members": [],
            "conflict_members": [],
        })
        return len(raw_clusters) - 1

    # Add verified claims
    for em in verified_claims:
        idx = find_or_create_cluster(em, is_conflict=False)
        raw_clusters[idx]["members"].append(em)
        # Upgrade representative if higher confidence
        if em.confidence > raw_clusters[idx]["representative_em"].confidence:
            raw_clusters[idx]["representative_em"] = em
            raw_clusters[idx]["representative_claim"] = em.claim

    # Add conflict claims to existing clusters (or create new if isolated)
    for em in conflict_claims:
        idx = find_or_create_cluster(em, is_conflict=True)
        raw_clusters[idx]["conflict_members"].append(em)

    return raw_clusters


def score_cluster(cl: dict) -> float:
    """
    Composite evidence strength score.
    Factors: distinct source count, avg confidence, bonus for multi-source consensus,
    penalty for contradictions.
    """
    members: List[EvidenceMatch] = cl["members"]
    conflict_members: List[EvidenceMatch] = cl["conflict_members"]

    if not members:
        return 0.0

    all_supporting = set()
    all_contradicting = set()
    total_confidence = 0

    for em in members:
        all_supporting.update(em.supporting_sources)
        all_contradicting.update(em.contradicting_sources)
        total_confidence += em.confidence

    for em in conflict_members:
        all_contradicting.update(em.supporting_sources)

    sup_count = len(all_supporting)
    con_count = len(all_contradicting)
    avg_conf = total_confidence / len(members) if members else 0

    # Multi-source bonus
    multi_source_bonus = min(sup_count * 5, 40)

    # Contradiction penalty
    con_penalty = con_count * 8

    return avg_conf + multi_source_bonus - con_penalty


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

async def run_evidence_clusterer(
    claims_out: ClaimVerificationOutput,
    emit_cb: Callable,
) -> ClusteredEvidenceOutput:
    """
    Cluster verified claims + conflict claims into topic groups.
    Outputs ranked ClusterGroup list ready for the Analyst.
    """
    verified = claims_out.verified_claims
    conflicts = claims_out.conflicts

    emit_cb("info", f"Clustering {len(verified)} verified + {len(conflicts)} conflict claims", "log")

    # Build a subject map from claim_id → subject using the claim text as fallback
    # (StructuredClaim subjects are passed through claim_id slug)
    subject_map = {em.claim_id: em.claim[:80] for em in verified + conflicts}

    raw = build_clusters(verified, conflicts, subject_map)

    if not raw:
        emit_cb("info", "No clusters formed — returning empty output", "log")
        return ClusteredEvidenceOutput(
            clusters=[],
            total_clusters=0,
            high_strength_clusters=0,
            contradicted_clusters=0,
            total_claims_processed=len(verified) + len(conflicts),
            total_sources_processed=0,
        )

    # Score and sort
    raw.sort(key=score_cluster, reverse=True)

    cluster_groups: List[ClusterGroup] = []
    all_sources: set = set()

    for cl in raw:
        members: List[EvidenceMatch] = cl["members"]
        conflict_members: List[EvidenceMatch] = cl["conflict_members"]

        if not members:
            continue

        sup_urls: set = set()
        con_urls: set = set()
        total_conf = 0

        for em in members:
            sup_urls.update(em.supporting_sources)
            con_urls.update(em.contradicting_sources)
            total_conf += em.confidence

        for em in conflict_members:
            con_urls.update(em.supporting_sources)

        all_sources.update(sup_urls)
        avg_conf = total_conf // len(members) if members else 0
        strength = score_cluster(cl)

        rep_claim = cl["representative_claim"]
        subject = cl["subject"]
        cluster_id = make_claim_slug(rep_claim)

        group = ClusterGroup(
            cluster_id=cluster_id,
            subject=subject,
            representative_claim=rep_claim,
            all_claims=[em.claim for em in members + conflict_members],
            supporting_sources=list(sup_urls),
            contradicting_sources=list(con_urls),
            support_count=len(sup_urls),
            contradiction_count=len(con_urls),
            has_contradiction=bool(conflict_members or con_urls),
            avg_confidence=avg_conf,
            evidence_strength=strength,
            claim_type=getattr(cl.get("representative_em"), "claim_type", "fact") if cl.get("representative_em") else "fact",
        )
        cluster_groups.append(group)

    high_strength = sum(1 for g in cluster_groups if g.evidence_strength > 50)
    contradicted = sum(1 for g in cluster_groups if g.has_contradiction)

    emit_cb("info", f"Formed {len(cluster_groups)} clusters | {high_strength} high-strength | {contradicted} with contradictions", "log")
    emit_cb("complete", f"Evidence clustered into {len(cluster_groups)} topic groups")

    return ClusteredEvidenceOutput(
        clusters=cluster_groups,
        total_clusters=len(cluster_groups),
        high_strength_clusters=high_strength,
        contradicted_clusters=contradicted,
        total_claims_processed=len(verified) + len(conflicts),
        total_sources_processed=len(all_sources),
    )
