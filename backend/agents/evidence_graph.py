import asyncio
import numpy as np
from typing import Callable, Dict, List
import uuid
import re
from urllib.parse import urlparse

from models.schemas import (
    ClaimVerificationOutput,
    FactCheckOutput,
    EvidenceGraphOutput,
    SourceNode,
    ClaimNode,
    TopicNode,
    EntityNode,
    Edge
)

# Optional ML dependencies for clustering
try:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.decomposition import TruncatedSVD
    from sklearn.cluster import AgglomerativeClustering
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False


def _slugify(text: str) -> str:
    slug = re.sub(r'[^a-z0-9\s-]', '', text.lower())
    slug = re.sub(r'[\s-]+', '-', slug).strip('-')
    return slug[:50]


async def run_evidence_graph_builder(
    claims_out: ClaimVerificationOutput,
    fc_out: FactCheckOutput,
    emit_cb: Callable
) -> EvidenceGraphOutput:
    
    emit_cb("info", "Building Evidence Graph...", "log")
    
    source_nodes: Dict[str, SourceNode] = {}
    claim_nodes: Dict[str, ClaimNode] = {}
    topic_nodes: Dict[str, TopicNode] = {}
    edges: List[Edge] = []
    
    # 1. Build Source Nodes
    for doc in fc_out.documents:
        domain = getattr(doc, "domain", None)
        if not domain:
            try:
                domain = urlparse(doc.url).netloc
            except:
                domain = "unknown"
                
        source_id = f"src_{_slugify(domain)}_{abs(hash(doc.url))}"[:30]
        source_nodes[doc.url] = SourceNode(
            id=source_id,
            url=doc.url,
            domain=domain,
            title=doc.title,
            source_type=getattr(doc, "source_type", "unknown"),
            quality_score=getattr(doc, "quality_score", None) or 50.0,
            quality_tier=getattr(doc, "quality_tier", None) or "Tier 4",
            publication_date=getattr(doc, "publication_date", "unknown"),
            freshness_label=getattr(doc, "freshness_label", "Unknown"),
            status=getattr(doc, "status", "pending"),
            reject_reason=getattr(doc, "reject_reason", None),
            extraction_status=getattr(doc, "extraction_status", "pending")
        )
        
    # 2. Build Claim Nodes & Source-Claim Edges
    valid_claims = claims_out.verified_claims + claims_out.conflicts
    claim_texts = []
    claim_ids = []
    
    for match in valid_claims:
        c_id = f"claim_{_slugify(match.claim)}"[:40]
        if c_id not in claim_nodes:
            claim_nodes[c_id] = ClaimNode(
                id=c_id,
                text=match.claim,
                subject="Extracted Claim"
            )
            claim_texts.append(match.claim)
            claim_ids.append(c_id)
            
        # Support edges
        for source_url in match.supporting_sources:
            if source_url in source_nodes and source_nodes[source_url].status == "passed":
                s_id = source_nodes[source_url].id
                edges.append(Edge(source_id=s_id, target_id=c_id, relationship="SUPPORTS", weight=1.0))
                
        # Contradict edges
        for source_url in match.contradicting_sources:
            if source_url in source_nodes and source_nodes[source_url].status == "passed":
                s_id = source_nodes[source_url].id
                edges.append(Edge(source_id=s_id, target_id=c_id, relationship="CONTRADICTS", weight=1.0))
            
    # 3. Topic Clustering — Subtopic Limiting: max 8–20 clusters
    n_claims = len(claim_texts)
    emit_cb("running", f"Evidence Graph: 0/{n_claims} claims clustered", "progress")
    
    if ML_AVAILABLE and len(claim_texts) > 2:
        try:
            # Phase 14 Fix: Replace PyTorch SentenceTransformer with memory-safe LSA (TF-IDF + SVD)
            # This completely eliminates OOM kills during the clustering stage.
            vectorizer = TfidfVectorizer(stop_words='english', min_df=2, max_df=0.95)
            
            # If we have very few claims, min_df=2 might return empty vocabulary
            try:
                tfidf_matrix = vectorizer.fit_transform(claim_texts)
            except ValueError:
                # Fallback to no min_df if vocabulary is too small
                vectorizer = TfidfVectorizer(stop_words='english')
                tfidf_matrix = vectorizer.fit_transform(claim_texts)
                
            n_samples = len(claim_texts)
            
            # Reduce dimensionality to capture semantic concepts (LSA)
            # Limit components to min(50, n_samples - 1)
            n_components = min(50, n_samples - 1)
            svd = TruncatedSVD(n_components=n_components, random_state=42)
            embeddings = svd.fit_transform(tfidf_matrix)
            
            # Subtopic Limiting (Phase 5)
            # Enforce exactly 8-20 high-quality clusters regardless of claim count
            target_clusters = min(20, max(8, n_samples // 5))
            if n_samples <= target_clusters:
                target_clusters = max(1, n_samples // 2)
                
            # Use strict Agglomerative Clustering to guarantee exact subtopic count
            # instead of HDBSCAN which fragments space
            clusterer = AgglomerativeClustering(n_clusters=target_clusters, metric='cosine', linkage='average')
            labels = clusterer.fit_predict(embeddings)
                
        except Exception as e:
            emit_cb("error", f"ML Clustering failed: {e}. Falling back to single topic.", "log")
            labels = [0] * len(claim_texts)
    else:
        labels = [0] * len(claim_texts)
        
    # Group into Topics
    unique_labels = set(labels)
    topic_mapping = {f"topic_{l}": {"claims": []} for l in unique_labels}
    entity_nodes: Dict[str, EntityNode] = {}
    
    for i, label in enumerate(labels):
        t_id = f"topic_{label}"
        if t_id not in topic_nodes:
            topic_nodes[t_id] = TopicNode(
                id=t_id,
                name=f"Topic {label + 1}" if label != -1 else "Uncategorized Claims"
            )
            
        c_id = claim_ids[i]
        topic_mapping[t_id]["claims"].append(claim_texts[i])
        edges.append(Edge(source_id=c_id, target_id=t_id, relationship="BELONGS_TO", weight=1.0))
        
        if (i + 1) % 20 == 0 or (i + 1) == n_claims:
            emit_cb("running", f"Evidence Graph: {i + 1}/{n_claims} claims clustered", "progress")
        
    from llm import get_llm
    from langchain_core.messages import HumanMessage
    from config import settings
    llm = get_llm("PLANNER", temperature=0.1)

    emit_cb("info", "Generating semantic topic labels...", "log")
    
    async def name_topic(t_id, t_claims):
        if not t_claims: return t_id, f"Topic {t_id}"
        sample = "\n".join([f"- {c}" for c in t_claims[:5]])
        prompt = f"Given these research claims:\n{sample}\n\nGenerate a short, semantic 2-5 word label for this topic cluster (e.g. 'Terahertz Spectrum Readiness'). Do NOT use quotes, markdown, or prefixes. Just the label."
        try:
            res = await llm.ainvoke([HumanMessage(content=prompt)])
            return t_id, res.content.strip()
        except:
            return t_id, f"Topic {t_id}"
            
    tasks = [name_topic(t_id, t_dict["claims"]) for t_id, t_dict in topic_mapping.items()]
    if tasks:
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for res in results:
            if isinstance(res, Exception): continue
            tid, name = res
            topic_nodes[tid].name = name
    
    emit_cb("info", f"Graph completed with {len(topic_nodes)} clusters", "log")
    return EvidenceGraphOutput(
        source_nodes=list(source_nodes.values()),
        claim_nodes=list(claim_nodes.values()),
        entity_nodes=list(entity_nodes.values()),
        topic_nodes=list(topic_nodes.values()),
        edges=edges
    )
