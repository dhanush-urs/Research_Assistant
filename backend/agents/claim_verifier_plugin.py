"""
Claim Verifier Agent Plugin for Research OS.

Fixes production defects:
- Lazy thread-safe embedding model loading (NO import-time HuggingFace download or double-load)
- Non-blocking encoding via asyncio.to_thread
- Strictly matches claims against status == "passed" documents (using normalized URLs)
- Handles single-claim inputs safely (no AgglomerativeClustering crash)
- Never fabricates verified claims when embeddings fail (explicitly marks "unverified")
- Counts independent domains (source_domain_count) and assigns explicit verification states:
  supported | partially_supported | contradicted | insufficient_evidence | unverified
- Avoids false numeric contradictions from differing publication years
"""

import asyncio
import logging
import re
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

import numpy as np
from sklearn.cluster import AgglomerativeClustering

from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from models.schemas import ClaimExtractionOutput, ClaimVerificationOutput, EvidenceMatch, FactCheckOutput
from services.academic_search import normalize_url

logger = logging.getLogger(__name__)

# Lazy singleton — never download models at import time!
_embedder_instance: Optional[Any] = None
_embedder_lock = threading.Lock()
SentenceTransformer = None  # Kept patchable for tests that monkeypatch module attribute


def _get_embedder():
    global _embedder_instance, SentenceTransformer
    if _embedder_instance is not None:
        return _embedder_instance
    with _embedder_lock:
        if _embedder_instance is not None:
            return _embedder_instance
        if SentenceTransformer is None:
            from sentence_transformers import SentenceTransformer as _ST
            SentenceTransformer = _ST
        _embedder_instance = SentenceTransformer("all-MiniLM-L6-v2")
        return _embedder_instance


def _root_domain(url: str) -> str:
    try:
        host = urlparse(url or "").netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        parts = host.split(".")
        if len(parts) >= 2:
            return ".".join(parts[-2:])
        return host
    except Exception:
        return ""


def similarity(c1: str, c2: str) -> float:
    """Calculate lexical overlap between two claim strings."""
    s1 = set(re.findall(r"[a-z0-9]+", (c1 or "").lower()))
    s2 = set(re.findall(r"[a-z0-9]+", (c2 or "").lower()))
    if not s1 or not s2:
        return 0.0
    return len(s1 & s2) / max(len(s1), len(s2))


def _non_year_numbers(text: str) -> set[str]:
    nums = set(re.findall(r"\b\d+(?:\.\d+)?%?\b", (text or "").lower()))
    return {n for n in nums if not re.fullmatch(r"(19|20)\d{2}", n)}


def detect_conflict(c1: str, c2: str) -> bool:
    """Detect likely factual contradiction between two semantically grouped claims."""
    sim = similarity(c1, c2)
    if sim <= 0.45:
        return False

    c1_lower = (c1 or "").lower()
    c2_lower = (c2 or "").lower()

    # Check non-year quantitative mismatches (e.g., "40% speedup" vs "12% speedup")
    nums1 = _non_year_numbers(c1_lower)
    nums2 = _non_year_numbers(c2_lower)
    if nums1 and nums2 and nums1 != nums2 and sim >= 0.55:
        return True

    # Check explicit polarity/negation flip
    negations = {"not", "never", "cannot", "can't", "won't", "false", "none", "no", "failed", "ineffective"}
    t1 = set(re.findall(r"[a-z']+", c1_lower))
    t2 = set(re.findall(r"[a-z']+", c2_lower))
    if bool(t1 & negations) != bool(t2 & negations):
        return True

    return False


class ClaimVerifierAgent(AgentPlugin):
    """Claim verifier plugin using lazy embeddings, clustering, and conflict detection."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._embedder_ready = False
        self._fallback_output = None
        self._emit_callback = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Claim Verifier",
            version="2.1.0",
            description="Claim verifier with lazy embeddings, domain independence checks, and verification states",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "semantic_clustering": True,
                "conflict_detection": True,
                "evidence_matching": True,
                "confidence_scoring": True,
                "verification_states": [
                    "supported",
                    "partially_supported",
                    "contradicted",
                    "insufficient_evidence",
                    "unverified",
                ],
            },
            tags=["verification", "claims", "evidence"],
        )

    async def initialize(self) -> None:
        # Do NOT download/double-load the model during registration; lazy-load on first execute.
        self._embedder_ready = True
        self._fallback_output = ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0)
        self._update_status(PluginStatus.IDLE)

    async def shutdown(self) -> None:
        self._embedder_ready = False
        self._update_status(PluginStatus.TERMINATED)

    async def health_check(self) -> Any:
        from core.plugin import PluginHealth
        self._update_uptime()
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.now(timezone.utc),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=100.0 if _embedder_instance is not None else 20.0,
            cpu_percent=1.0,
            latency_ms=100.0,
        )

    async def validate(self) -> bool:
        return self._embedder_ready

    async def capabilities(self) -> Dict[str, Any]:
        return {
            "semantic_clustering": True,
            "conflict_detection": True,
            "evidence_matching": True,
            "confidence_scoring": True,
            "embedding_model": "all-MiniLM-L6-v2",
            "distance_threshold": 0.30,
        }

    async def dependencies(self) -> list:
        return []

    def set_emit_callback(self, callback: Callable) -> None:
        self._emit_callback = callback

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        return {
            "strategy": "semantic_clustering",
            "estimated_duration": 30,
            "requires_embedding_model": True,
        }

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = datetime.now(timezone.utc)
        try:
            fact_check_output = input_data.context.get("fact_checker")
            claims_output = input_data.context.get("claim_extractor")
            if fact_check_output is None or claims_output is None:
                raise ValueError("Both fact checker and claim extractor outputs required in context")

            if isinstance(fact_check_output, dict):
                fact_check_output = FactCheckOutput(**fact_check_output)
            if isinstance(claims_output, dict):
                claims_output = ClaimExtractionOutput(**claims_output)

            result = await run_claim_verifier(
                fact_check_output,
                claims_output,
                self._emit_callback or (lambda *args, **kwargs: None),
            )
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "verified_claims": len(result.verified_claims),
                    "conflicts": len(result.conflicts),
                    "total_rejected": result.total_rejected,
                },
            )
        except Exception as exc:
            self._record_error(str(exc))
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            return AgentOutput(
                result=self._fallback_output.model_dump(),
                status="error",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(exc)},
            )

    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {}),
        )
        return await self.execute(input_data)

    async def cancel(self) -> None:
        self._update_status(PluginStatus.CANCELLED)

    async def checkpoint(self) -> AgentCheckpoint:
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.now(timezone.utc),
            state={},
            progress=1.0,
            status=self._status,
        )


def _cluster_embeddings(embeddings: np.ndarray) -> List[int]:
    n = len(embeddings)
    if n <= 1:
        return [0] * n
    clusterer = AgglomerativeClustering(
        n_clusters=None,
        distance_threshold=0.30,
        metric="cosine",
        linkage="average",
    )
    return list(clusterer.fit_predict(embeddings))


async def run_claim_verifier(
    fc_out: FactCheckOutput,
    claims_out: ClaimExtractionOutput,
    emit_cb: Callable,
) -> ClaimVerificationOutput:
    """Verify claims against accepted documents using semantic clustering and conflict checks."""
    all_claims = claims_out.claims
    total = len(all_claims)
    if total == 0:
        return ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=0)

    # STRICT: Only match claims against accepted documents
    passed_docs = [d for d in fc_out.documents if getattr(d, "status", "") == "passed"]
    doc_map = {}
    for d in passed_docs:
        doc_map[d.url] = d
        norm = normalize_url(d.url)
        if norm:
            doc_map[norm] = d

    claim_strs: List[str] = []
    valid_claims = []
    rejected_missing_source = 0
    for claim_obj in all_claims:
        src_id = getattr(claim_obj, "source_id", "") or ""
        doc = doc_map.get(src_id) or doc_map.get(normalize_url(src_id))
        if not doc:
            rejected_missing_source += 1
            continue
        claim_str = (getattr(claim_obj, "atomic_statement", "") or "").strip()
        if not claim_str:
            rejected_missing_source += 1
            continue
        claim_strs.append(claim_str)
        valid_claims.append((claim_obj, doc))

    if not valid_claims:
        return ClaimVerificationOutput(verified_claims=[], conflicts=[], total_rejected=total)

    # Attempt semantic embedding off the event loop; NEVER fabricate verified claims on failure
    embeddings_available = False
    cluster_labels: List[int] = list(range(len(valid_claims)))
    try:
        emit_cb("running", f"Claim Verifier: Embedding {len(valid_claims)} claims...", "progress")
        model = await asyncio.to_thread(_get_embedder)
        embeddings = await asyncio.to_thread(model.encode, claim_strs)
        embeddings_arr = np.asarray(embeddings, dtype=float)
        if embeddings_arr.ndim == 2 and len(embeddings_arr) == len(valid_claims):
            # Guard against zero-norm or constant vectors breaking cosine distance
            norms = np.linalg.norm(embeddings_arr, axis=1)
            if np.all(norms > 0) and len(valid_claims) > 1:
                cluster_labels = await asyncio.to_thread(_cluster_embeddings, embeddings_arr)
            elif len(valid_claims) == 1:
                cluster_labels = [0]
            embeddings_available = True
    except Exception as exc:
        logger.warning(f"Claim verifier embeddings unavailable: {type(exc).__name__}: {str(exc)[:120]}")
        emit_cb("warning", f"Embeddings unavailable ({type(exc).__name__}); marking claims as unverified.", "log")
        embeddings_available = False

    if not embeddings_available:
        unverified_matches = []
        for claim_obj, doc in valid_claims:
            unverified_matches.append(EvidenceMatch(
                claim=(getattr(claim_obj, "atomic_statement", "") or "").strip(),
                supporting_sources=[doc.url],
                contradicting_sources=[],
                support_count=1,
                contradiction_count=0,
                confidence=0.0,
                verification_status="unverified",
                source_domain_count=1 if _root_domain(doc.url) else 0,
                supporting_quotes=[getattr(claim_obj, "exact_quote", "") or ""] if getattr(claim_obj, "exact_quote", "") else [],
            ))
        return ClaimVerificationOutput(
            verified_claims=unverified_matches,
            conflicts=[],
            total_rejected=rejected_missing_source,
        )

    dedup_map: Dict[str, dict] = {}
    cluster_to_canonical: Dict[int, str] = {}

    for i, label in enumerate(cluster_labels):
        claim_obj, doc = valid_claims[i]
        claim_str = claim_strs[i]
        quote = (getattr(claim_obj, "exact_quote", "") or "").strip()

        if label not in cluster_to_canonical:
            cluster_to_canonical[label] = claim_str
            dedup_map[claim_str] = {
                "supporting": [doc],
                "contradicting": [],
                "quotes": [quote] if quote else [],
            }
        else:
            canonical_str = cluster_to_canonical[label]
            if detect_conflict(claim_str, canonical_str):
                dedup_map[canonical_str]["contradicting"].append(doc)
            else:
                dedup_map[canonical_str]["supporting"].append(doc)
                if quote and quote not in dedup_map[canonical_str]["quotes"]:
                    dedup_map[canonical_str]["quotes"].append(quote)

    verified: List[EvidenceMatch] = []
    conflicts: List[EvidenceMatch] = []
    total_rejected = rejected_missing_source
    total_docs_in_corpus = max(1, len(passed_docs))

    for canonical, cluster in dedup_map.items():
        supports = cluster["supporting"]
        contradicts = cluster["contradicting"]

        sup_urls = sorted(set(s.url for s in supports))
        con_urls = sorted(set(s.url for s in contradicts))
        sup_domains = {d for d in (_root_domain(u) for u in sup_urls) if d}
        support_count = len(sup_urls)
        contradiction_count = len(con_urls)

        if not sup_urls:
            total_rejected += 1
            continue

        scores = [float(getattr(s, "quality_score", 0) or 0) for s in supports]
        base_score = max(scores) if scores else 0.0
        bonus = (sum(scores) - base_score) * 0.15 if len(scores) > 1 else 0.0
        avg_quality = min(100.0, base_score + bonus)
        total_sources_discussing = support_count + contradiction_count
        agreement_rate = (support_count / total_sources_discussing) * 100.0
        domain_factor = min(100.0, (len(sup_domains) / min(3, total_docs_in_corpus)) * 100.0)
        contradiction_penalty = contradiction_count * 20.0

        confidence = (avg_quality * 0.4) + (agreement_rate * 0.35) + (domain_factor * 0.25) - contradiction_penalty
        confidence = float(min(max(int(round(confidence)), 0), 100))

        # Explicit verification state — semantic similarity alone is NOT proof of corroboration!
        if contradiction_count > 0 and support_count > 0:
            v_status = "contradicted"
        elif len(sup_domains) >= 2 and contradiction_count == 0:
            v_status = "supported"
        elif support_count >= 2 and len(sup_domains) == 1:
            v_status = "partially_supported"
        else:
            v_status = "insufficient_evidence"

        match = EvidenceMatch(
            claim=canonical,
            supporting_sources=sup_urls,
            contradicting_sources=con_urls,
            support_count=support_count,
            contradiction_count=contradiction_count,
            confidence=confidence,
            verification_status=v_status,
            source_domain_count=len(sup_domains),
            supporting_quotes=cluster["quotes"][:5],
        )

        if contradiction_count > 0:
            conflicts.append(match)
        else:
            verified.append(match)

    emit_cb(
        "info",
        f"Verified {len(verified)} canonical claims | {len(conflicts)} conflicts | {total_rejected} rejected",
        "log",
    )
    return ClaimVerificationOutput(
        verified_claims=verified,
        conflicts=conflicts,
        total_rejected=total_rejected,
    )
