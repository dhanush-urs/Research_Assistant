"""
Evidence Graph Agent Plugin for Research OS.

Fixes production defects:
- Preserves FULL source URL on SourceNode.url (previously stored only netloc!)
- Uses deterministic SHA-256 IDs (no Python randomized hash(), no slug truncation collisions!)
- Preserves academic metadata (authors, publication_year, doi, venue, pdf_url) and claim verification status
- Fixes TruncatedSVD n_components bounds crash
- Routes topic labeling to LIGHTWEIGHT profile (Groq gpt-oss-20b) with bounded concurrency
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List
from urllib.parse import urlparse

from langchain_core.messages import HumanMessage

from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from llm import get_llm
from models.schemas import (
    ClaimNode,
    ClaimVerificationOutput,
    Edge,
    EntityNode,
    EvidenceGraphOutput,
    FactCheckOutput,
    SourceNode,
    TopicNode,
)
from services.academic_search import normalize_url
from services.citation_engine import make_stable_claim_id, make_stable_source_id

logger = logging.getLogger(__name__)

try:
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.decomposition import TruncatedSVD
    from sklearn.feature_extraction.text import TfidfVectorizer
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False


class EvidenceGraphAgent(AgentPlugin):
    """Evidence graph builder agent plugin."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Evidence Graph",
            version="2.1.0",
            description="Deterministic knowledge graph builder preserving full provenance and metadata",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "graph_building": True,
                "topic_clustering": True,
                "edge_creation": True,
                "ml_clustering": ML_AVAILABLE,
            },
            tags=["graph", "knowledge", "evidence"],
        )

    async def initialize(self) -> None:
        self._llm = get_llm("LIGHTWEIGHT", temperature=0.1)
        self._fallback_output = EvidenceGraphOutput(
            source_nodes=[], claim_nodes=[], entity_nodes=[], topic_nodes=[], edges=[]
        )
        self._update_status(PluginStatus.IDLE)

    async def shutdown(self) -> None:
        self._llm = None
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
            memory_mb=100.0,
            cpu_percent=1.0,
            latency_ms=100.0,
        )

    async def validate(self) -> bool:
        return self._llm is not None

    async def capabilities(self) -> Dict[str, Any]:
        return {
            "graph_building": True,
            "topic_clustering": True,
            "edge_creation": True,
            "ml_clustering": ML_AVAILABLE,
            "max_topics": 20,
            "min_topics": 1,
        }

    async def dependencies(self) -> list:
        return []

    def set_emit_callback(self, callback: Callable) -> None:
        self._emit_callback = callback

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        return {
            "strategy": "graph_construction",
            "estimated_duration": 30,
            "requires_llm": True,
            "ml_clustering": ML_AVAILABLE,
        }

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = datetime.now(timezone.utc)
        try:
            claims_output = input_data.context.get("claim_verifier")
            fact_check_output = input_data.context.get("fact_checker")
            if claims_output is None or fact_check_output is None:
                raise ValueError("Both claim verifier and fact check outputs required in context")

            if isinstance(claims_output, dict):
                claims_output = ClaimVerificationOutput(**claims_output)
            if isinstance(fact_check_output, dict):
                fact_check_output = FactCheckOutput(**fact_check_output)

            result = await run_evidence_graph_builder(
                claims_output,
                fact_check_output,
                self._emit_callback or (lambda *args, **kwargs: None),
            )
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "source_nodes": len(result.source_nodes),
                    "claim_nodes": len(result.claim_nodes),
                    "topic_nodes": len(result.topic_nodes),
                    "entity_nodes": len(result.entity_nodes),
                    "edges": len(result.edges),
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


def _cluster_claim_texts(claim_texts: List[str]) -> List[int]:
    """
    Robustly cluster claims without zero-vector crashes or forced over-splitting.
    - Retries TfidfVectorizer with min_df=1 when min_df=2 drops all tokens of any claim.
    - Routes any remaining zero-norm (stop-word-only) claim to cluster -1 (Uncategorized).
    - Uses L2-normalized vectors + Euclidean linkage (equivalent to cosine distance,
      immune to cosine zero-vector ValueError).
    - Selects cluster count via best silhouette score so cohesive topics stay intact
      while multi-faceted topics split naturally into meaningful clusters.
    """
    n_samples = len(claim_texts)
    if not ML_AVAILABLE or n_samples <= 2:
        return [0] * n_samples

    import warnings
    import numpy as np
    from sklearn.metrics import silhouette_score
    from sklearn.preprocessing import normalize

    vectorizer = TfidfVectorizer(stop_words="english", min_df=2, max_df=0.95, dtype=np.float32)
    try:
        tfidf_matrix = vectorizer.fit_transform(claim_texts)
    except ValueError:
        vectorizer = TfidfVectorizer(stop_words="english", min_df=1, dtype=np.float32)
        tfidf_matrix = vectorizer.fit_transform(claim_texts)

    row_norms = np.asarray(tfidf_matrix.multiply(tfidf_matrix).sum(axis=1)).ravel()
    if (row_norms <= 1e-12).any():
        # Retry with min_df=1 to recover rare technical terms dropped by min_df=2
        vectorizer = TfidfVectorizer(stop_words="english", min_df=1, dtype=np.float32)
        tfidf_matrix = vectorizer.fit_transform(claim_texts)
        row_norms = np.asarray(tfidf_matrix.multiply(tfidf_matrix).sum(axis=1)).ravel()

    valid_idx = np.where(row_norms > 1e-12)[0]
    labels = [-1] * n_samples
    if len(valid_idx) <= 2 or tfidf_matrix.shape[1] <= 1:
        for i in valid_idx:
            labels[int(i)] = 0
        return labels

    valid_matrix = tfidf_matrix[valid_idx]
    n_valid, n_features = valid_matrix.shape
    n_components = min(32, n_valid - 1, n_features - 1)
    if n_components >= 2 and n_features > 32:
        with warnings.catch_warnings():
            # Apple Accelerate BLAS raises spurious float matmul flags inside scipy/sklearn randomized SVD
            warnings.simplefilter("ignore", RuntimeWarning)
            svd = TruncatedSVD(n_components=n_components, algorithm="arpack", random_state=42)
            dense = svd.fit_transform(valid_matrix).astype(np.float64, copy=False)
    else:
        dense = valid_matrix.toarray().astype(np.float64, copy=False)

    embeddings = normalize(dense, norm="l2")
    emb_norms = np.linalg.norm(embeddings, axis=1)
    nonzero_mask = emb_norms > 1e-12
    if not nonzero_mask.all():
        active_indices = valid_idx[nonzero_mask]
        embeddings = embeddings[nonzero_mask]
    else:
        active_indices = valid_idx

    n_active = len(active_indices)
    if n_active <= 2:
        for i in active_indices:
            labels[int(i)] = 0
        return labels

    if not np.isfinite(embeddings).all():
        embeddings = np.nan_to_num(embeddings, nan=0.0, posinf=0.0, neginf=0.0)

    # Choose optimal k by silhouette score without forcing arbitrary splitting
    max_k = min(10, max(2, n_active // 4))
    if max_k < 2:
        max_k = 2
    if max_k >= n_active:
        max_k = n_active - 1

    best_k = 2
    best_labels = None
    best_score = -2.0
    for k in range(2, max_k + 1):
        try:
            with warnings.catch_warnings():
                # Apple Accelerate BLAS triggers spurious FP flags on finite float64 matmul in silhouette_score
                warnings.simplefilter("ignore", RuntimeWarning)
                clusterer = AgglomerativeClustering(n_clusters=k, metric="euclidean", linkage="ward")
                cand = clusterer.fit_predict(embeddings)
                if len(set(cand)) < 2:
                    continue
                score = float(silhouette_score(embeddings, cand, metric="euclidean"))
            if np.isfinite(score) and score > best_score:
                best_score = score
                best_k = k
                best_labels = cand
        except Exception:
            continue

    if best_labels is None:
        for i in active_indices:
            labels[int(i)] = 0
        return labels

    # Only keep single cluster if truly indistinguishable (silhouette effectively zero/negative AND tiny corpus)
    if best_score < 0.0 and n_active <= 6:
        for i in active_indices:
            labels[int(i)] = 0
        return labels

    _ = best_k
    for pos, orig_idx in enumerate(active_indices):
        labels[int(orig_idx)] = int(best_labels[pos])
    return labels


async def run_evidence_graph_builder(
    claims_out: ClaimVerificationOutput,
    fc_out: FactCheckOutput,
    emit_cb: Callable,
) -> EvidenceGraphOutput:
    """Build deterministic evidence graph preserving full source URLs and provenance."""
    emit_cb("info", "Building Evidence Graph...", "log")

    source_nodes: Dict[str, SourceNode] = {}
    url_lookup: Dict[str, SourceNode] = {}
    claim_nodes: Dict[str, ClaimNode] = {}
    topic_nodes: Dict[str, TopicNode] = {}
    entity_nodes: Dict[str, EntityNode] = {}
    edges: List[Edge] = []
    seen_edges: set[tuple] = set()

    def add_edge(src_id: str, tgt_id: str, rel: str, weight: float = 1.0):
        key = (src_id, tgt_id, rel)
        if key not in seen_edges:
            seen_edges.add(key)
            edges.append(Edge(source_id=src_id, target_id=tgt_id, relationship=rel, weight=weight))

    # 1. Build Source Nodes (preserve FULL URL and academic metadata!)
    for doc in fc_out.documents:
        domain = getattr(doc, "domain", None) or ""
        if not domain:
            try:
                domain = urlparse(doc.url).netloc.lower().replace("www.", "")
            except Exception:
                domain = "unknown"

        source_id = make_stable_source_id(doc.url, domain)
        is_peer = bool(
            getattr(doc, "doi", None)
            or str(getattr(doc, "quality_tier", "")) == "Tier 1"
            or "journal" in str(getattr(doc, "source_type", "")).lower()
        )
        node = SourceNode(
            id=source_id,
            url=doc.url,  # FIXED: full URL, NOT netloc!
            domain=domain,
            title=doc.title,
            source_type=getattr(doc, "source_type", "unknown"),
            quality_score=float(getattr(doc, "quality_score", None) or 50.0),
            quality_tier=getattr(doc, "quality_tier", None) or "Tier 4",
            credibility_score=float(getattr(doc, "quality_score", None) or 50.0),
            is_peer_reviewed=is_peer,
            publication_date=getattr(doc, "publication_date", "unknown"),
            freshness_label=getattr(doc, "freshness_label", "Unknown"),
            status=getattr(doc, "status", "pending"),
            reject_reason=getattr(doc, "reject_reason", None),
            extraction_status=getattr(doc, "extraction_status", "pending"),
            authors=list(getattr(doc, "authors", None) or []),
            publication_year=getattr(doc, "publication_year", None),
            doi=getattr(doc, "doi", None),
            venue=getattr(doc, "venue", None),
            pdf_url=getattr(doc, "pdf_url", None),
        )
        source_nodes[doc.url] = node
        url_lookup[doc.url] = node
        norm = normalize_url(doc.url)
        if norm:
            url_lookup[norm] = node

    # 2. Build Claim Nodes & Source-Claim provenance edges (no orphan edges!)
    valid_claims = list(claims_out.verified_claims) + list(claims_out.conflicts)
    claim_texts: List[str] = []
    claim_ids: List[str] = []

    for match in valid_claims:
        first_src = match.supporting_sources[0] if match.supporting_sources else ""
        c_id = make_stable_claim_id(match.claim, first_src)
        if c_id not in claim_nodes:
            claim_nodes[c_id] = ClaimNode(
                id=c_id,
                text=match.claim,
                subject="Extracted Claim",
                verification_status=getattr(match, "verification_status", "unverified"),
                confidence=float(getattr(match, "confidence", 0.0)),
            )
            claim_texts.append(match.claim)
            claim_ids.append(c_id)

        for source_url in match.supporting_sources:
            s_node = url_lookup.get(source_url) or url_lookup.get(normalize_url(source_url))
            if s_node and s_node.status == "passed":
                add_edge(s_node.id, c_id, "SUPPORTS", weight=1.0)

        for source_url in match.contradicting_sources:
            s_node = url_lookup.get(source_url) or url_lookup.get(normalize_url(source_url))
            if s_node and s_node.status == "passed":
                add_edge(s_node.id, c_id, "CONTRADICTS", weight=1.0)

    # 3. Topic Clustering (CPU work off event loop)
    n_claims = len(claim_texts)
    if n_claims == 0:
        emit_cb("info", "No claims to cluster; returning source-only evidence graph.", "log")
        return EvidenceGraphOutput(
            source_nodes=list(source_nodes.values()),
            claim_nodes=[],
            entity_nodes=[],
            topic_nodes=[],
            edges=edges,
        )

    try:
        labels = await asyncio.to_thread(_cluster_claim_texts, claim_texts)
    except Exception as exc:
        emit_cb("warning", f"ML clustering failed ({type(exc).__name__}); using single cluster.", "log")
        labels = [0] * n_claims

    unique_labels = sorted(set(labels))
    topic_mapping: Dict[str, Dict[str, List[str]]] = {f"topic_{lbl}": {"claims": []} for lbl in unique_labels}
    for i, label in enumerate(labels):
        t_id = f"topic_{label}"
        if t_id not in topic_nodes:
            topic_nodes[t_id] = TopicNode(id=t_id, name=f"Topic {label + 1}" if label != -1 else "Uncategorized Claims")
        c_id = claim_ids[i]
        topic_mapping[t_id]["claims"].append(claim_texts[i])
        add_edge(c_id, t_id, "BELONGS_TO", weight=1.0)

    # 4. Semantic topic naming using LIGHTWEIGHT model with bounded concurrency
    llm = get_llm("LIGHTWEIGHT", temperature=0.1)
    sem = asyncio.Semaphore(3)

    async def name_topic(t_id: str, t_claims: List[str]):
        if not t_claims:
            return t_id, f"Topic {t_id}"
        sample = "\n".join(f"- {c[:160]}" for c in t_claims[:5])
        prompt = (
            f"Given these research claims:\n{sample}\n\n"
            "Generate a concise 2-5 word topic title. Return ONLY the plain title, no quotes or markdown."
        )
        async with sem:
            try:
                res = await asyncio.wait_for(llm.ainvoke([HumanMessage(content=prompt)]), timeout=30.0)
                cleaned = re.sub(r'^["\'`#*\-\s]+|["\'`\s]+$', "", (res.content or "").strip())
                return t_id, (cleaned[:60] if cleaned else topic_nodes[t_id].name)
            except Exception:
                return t_id, topic_nodes[t_id].name

    results = await asyncio.gather(*(name_topic(tid, td["claims"]) for tid, td in topic_mapping.items()))
    for tid, name in results:
        topic_nodes[tid].name = name
        topic_nodes[tid].semantic_name = name

    emit_cb("info", f"Graph completed: {len(source_nodes)} sources, {len(claim_nodes)} claims, {len(topic_nodes)} clusters", "log")
    return EvidenceGraphOutput(
        source_nodes=list(source_nodes.values()),
        claim_nodes=list(claim_nodes.values()),
        entity_nodes=list(entity_nodes.values()),
        topic_nodes=list(topic_nodes.values()),
        edges=edges,
    )
