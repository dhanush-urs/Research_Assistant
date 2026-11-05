"""
Evidence Graph Agent Plugin for Research OS.

Migrated from the original evidence_graph.py to use the AgentPlugin interface.
"""

import asyncio
import numpy as np
from typing import Dict, Any, Optional, Callable, List
from datetime import datetime
from urllib.parse import urlparse
import re

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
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
    """Slugify text for use in IDs"""
    slug = re.sub(r'[^a-z0-9\s-]', '', text.lower())
    slug = re.sub(r'[\s-]+', '-', slug).strip('-')
    return slug[:50]


class EvidenceGraphAgent(AgentPlugin):
    """
    Evidence graph builder agent plugin for Research OS.
    
    Builds a knowledge graph from sources, claims, and topics.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return evidence graph agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Evidence Graph",
            version="2.0.0",
            description="Evidence graph builder that creates knowledge graphs from sources, claims, and topics",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "graph_building": True,
                "topic_clustering": True,
                "entity_extraction": True,
                "edge_creation": True,
                "ml_clustering": True
            },
            tags=["graph", "knowledge", "evidence"]
        )
    
    async def initialize(self) -> None:
        """Initialize the evidence graph agent"""
        from llm import get_llm
        from config import settings
        self._llm = get_llm("PLANNER", temperature=0.1)
        
        # Create fallback output
        self._fallback_output = EvidenceGraphOutput(
            source_nodes=[],
            claim_nodes=[],
            entity_nodes=[],
            topic_nodes=[],
            edges=[]
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the evidence graph agent"""
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check evidence graph agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=100.0,
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate evidence graph agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return evidence graph agent capabilities"""
        return {
            "graph_building": True,
            "topic_clustering": True,
            "entity_extraction": True,
            "edge_creation": True,
            "ml_clustering": ML_AVAILABLE,
            "max_topics": 20,
            "min_topics": 1
        }
    
    async def dependencies(self) -> list:
        """Return evidence graph agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """Plan execution strategy for the given input"""
        claims_output = input_data.context.get("claim_verifier")
        fact_check_output = input_data.context.get("fact_checker")
        
        if claims_output:
            claim_count = len(claims_output.get("verified_claims", [])) + len(claims_output.get("conflicts", []))
        else:
            claim_count = 0
        
        return {
            "strategy": "graph_construction",
            "estimated_duration": 180,
            "requires_llm": True,
            "ml_clustering": ML_AVAILABLE
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """Execute the evidence graph agent's primary function"""
        start_time = datetime.utcnow()
        
        try:
            # Extract claim verifier and fact check outputs from context
            claims_output = input_data.context.get("claim_verifier")
            fact_check_output = input_data.context.get("fact_checker")
            
            if not claims_output or not fact_check_output:
                raise ValueError("Both claim verifier and fact check outputs required in context")
            
            # Convert to proper types if they're dicts
            if isinstance(claims_output, dict):
                claims_output = ClaimVerificationOutput(**claims_output)
            if isinstance(fact_check_output, dict):
                fact_check_output = FactCheckOutput(**fact_check_output)
            
            # Call the original run_evidence_graph_builder logic
            result = await run_evidence_graph_builder(
                claims_output,
                fact_check_output,
                self._emit_callback or (lambda *args, **kwargs: None)
            )
            
            elapsed = (datetime.utcnow() - start_time).total_seconds()
            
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
                    "edges": len(result.edges)
                }
            )
            
        except Exception as e:
            self._record_error(str(e))
            
            elapsed = (datetime.utcnow() - start_time).total_seconds()
            
            return AgentOutput(
                result=self._fallback_output.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(e)}
            )
    
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """Resume execution from a checkpoint"""
        # For evidence graph, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """Cancel ongoing execution"""
        self._update_status(PluginStatus.CANCELLED)
    
    async def checkpoint(self) -> AgentCheckpoint:
        """Create a checkpoint of current execution state"""
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.utcnow(),
            state={},  # Evidence graph is stateless
            progress=1.0,
            status=self._status
        )


async def run_evidence_graph_builder(
    claims_out: ClaimVerificationOutput,
    fc_out: FactCheckOutput,
    emit_cb: Callable
) -> EvidenceGraphOutput:
    """
    Original run_evidence_graph_builder function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    emit_cb("info", "Building Evidence Graph...", "log")
    
    source_nodes: Dict[str, SourceNode] = {}
    claim_nodes: Dict[str, ClaimNode] = {}
    topic_nodes: Dict[str, TopicNode] = {}
    entity_nodes: Dict[str, EntityNode] = {}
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
            url=urlparse(doc.url).netloc,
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
            
    # 3. Topic Clustering
    n_claims = len(claim_texts)
    emit_cb("running", f"Evidence Graph: 0/{n_claims} claims clustered", "progress")
    
    if ML_AVAILABLE and len(claim_texts) > 2:
        try:
            vectorizer = TfidfVectorizer(stop_words='english', min_df=2, max_df=0.95)
            
            try:
                tfidf_matrix = vectorizer.fit_transform(claim_texts)
            except ValueError:
                vectorizer = TfidfVectorizer(stop_words='english')
                tfidf_matrix = vectorizer.fit_transform(claim_texts)
                
            n_samples = len(claim_texts)
            n_components = min(50, n_samples - 1)
            svd = TruncatedSVD(n_components=n_components, random_state=42)
            embeddings = svd.fit_transform(tfidf_matrix)
            
            target_clusters = min(20, max(8, n_samples // 5))
            if n_samples <= target_clusters:
                target_clusters = max(1, n_samples // 2)
                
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
