"""
Claim Verifier Agent Plugin for Research OS.

Migrated from the original claim_verifier.py to use the AgentPlugin interface.
"""

import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.cluster import AgglomerativeClustering
from typing import Dict, Any, Optional, Callable, List
from datetime import datetime

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import FactCheckOutput, ClaimExtractionOutput, ClaimVerificationOutput, EvidenceMatch
import re


# Load small, fast local embedding model for semantic verification
embedder = SentenceTransformer('all-MiniLM-L6-v2')


def similarity(c1: str, c2: str) -> float:
    """Calculate similarity between two claim strings"""
    s1 = set(c1.lower().split())
    s2 = set(c2.lower().split())
    if not s1 or not s2:
        return 0.0
    inter = s1.intersection(s2)
    return len(inter) / max(len(s1), len(s2))


def detect_conflict(c1: str, c2: str) -> bool:
    """Detect if two claims contradict each other"""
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


class ClaimVerifierAgent(AgentPlugin):
    """
    Claim verifier agent plugin for Research OS.
    
    Verifies claims using semantic clustering and conflict detection.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._embedder = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return claim verifier agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Claim Verifier",
            version="2.0.0",
            description="Claim verification agent using semantic clustering and conflict detection",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "semantic_clustering": True,
                "conflict_detection": True,
                "evidence_matching": True,
                "confidence_scoring": True
            },
            tags=["verification", "claims", "evidence"]
        )
    
    async def initialize(self) -> None:
        """Initialize the claim verifier agent"""
        self._embedder = SentenceTransformer('all-MiniLM-L6-v2')
        
        # Create fallback output
        self._fallback_output = ClaimVerificationOutput(
            verified_claims=[],
            conflicts=[],
            total_rejected=0
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the claim verifier agent"""
        self._embedder = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check claim verifier agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=100.0,  # Embedding model is larger
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate claim verifier agent state"""
        return self._embedder is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return claim verifier agent capabilities"""
        return {
            "semantic_clustering": True,
            "conflict_detection": True,
            "evidence_matching": True,
            "confidence_scoring": True,
            "embedding_model": "all-MiniLM-L6-v2",
            "distance_threshold": 0.30
        }
    
    async def dependencies(self) -> list:
        """Return claim verifier agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """Plan execution strategy for the given input"""
        claims_output = input_data.context.get("claim_extractor")
        
        if claims_output:
            claim_count = len(claims_output.get("claims", []))
        else:
            claim_count = 0
        
        return {
            "strategy": "semantic_clustering",
            "estimated_duration": 60,
            "requires_embedding_model": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """Execute the claim verifier agent's primary function"""
        start_time = datetime.utcnow()
        
        try:
            # Extract fact check and claims outputs from context
            fact_check_output = input_data.context.get("fact_checker")
            claims_output = input_data.context.get("claim_extractor")
            
            if not fact_check_output or not claims_output:
                raise ValueError("Both fact checker and claim extractor outputs required in context")
            
            # Convert to proper types if they're dicts
            if isinstance(fact_check_output, dict):
                fact_check_output = FactCheckOutput(**fact_check_output)
            if isinstance(claims_output, dict):
                claims_output = ClaimExtractionOutput(**claims_output)
            
            # Call the original run_claim_verifier logic
            result = await run_claim_verifier(
                fact_check_output,
                claims_output,
                self._emit_callback or (lambda *args, **kwargs: None)
            )
            
            elapsed = (datetime.utcnow() - start_time).total_seconds()
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "verified_claims": len(result.verified_claims),
                    "conflicts": len(result.conflicts),
                    "total_rejected": result.total_rejected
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
        # For claim verifier, resume is same as execute since it's stateless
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
            state={},  # Claim verifier is stateless
            progress=1.0,
            status=self._status
        )


async def run_claim_verifier(fc_out: FactCheckOutput, claims_out: ClaimExtractionOutput, emit_cb: Callable) -> ClaimVerificationOutput:
    """
    Original run_claim_verifier function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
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
    
    # Build EvidenceMatch objects from the deduplicated clusters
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
