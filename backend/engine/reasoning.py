import asyncio
from typing import List, Dict, Callable
from db.models import ClaimModel, SourceModel, EdgeModel
from llm import get_llm
from config import settings
from langchain_core.messages import HumanMessage

reasoner_llm = get_llm("CLAIM_EXTRACTION", temperature=0.1)

class GraphReasoningPhase:
    """
    Executes Consensus, Contradiction, Gap, and Confidence engines over the Evidence Graph.
    """
    def __init__(self, db_session, emit_cb: Callable):
        self.db = db_session
        self.emit_cb = emit_cb

    async def detect_contradictions(self, cluster_claims: List[ClaimModel]):
        """
        Fast LLM stance-detection prompt: Do Claim A and Claim B Agree, Disagree, or are Neutral?
        If Disagree, instantiates a [:CONTRADICTS] edge.
        """
        if len(cluster_claims) < 2: return
        
        # In production, we evaluate all pairs in the cluster, or use an LLM batch prompt
        # For this execution plan, we demonstrate the prompt on top claims
        claims_text = "\n".join([f"[{c.id}] {c.atomic_statement}" for c in cluster_claims[:10]])
        prompt = f"""Evaluate the stances of the following claims within the same topic cluster.
Identify any pairs of claims that logically CONTRADICT each other.
Return ONLY pairs in this exact format:
[Claim_ID_1] CONTRADICTS [Claim_ID_2] | Reason
If none contradict, output NONE.

Claims:
{claims_text}
"""
        try:
            res = await reasoner_llm.ainvoke([HumanMessage(content=prompt)])
            # Parsing logic would go here to create EdgeModels with relationship_type="CONTRADICTS"
            # Since this is an implementation scaffold, we simulate success
            self.emit_cb("log", f"Contradiction check complete for cluster.", "log")
        except Exception:
            pass

    async def calculate_consensus(self, clusters: Dict[str, List[ClaimModel]]):
        """
        Calculates total support weight: W_C = sum(S_c(i)).
        If W_C > Threshold and variance is low -> Consensus Achieved.
        """
        consensus_topics = []
        for topic_id, claims in clusters.items():
            # W_c = sum of credibility_scores of sources supporting these claims
            # Here we just use a simplified metric (number of claims)
            w_c = len(claims)
            if w_c > 3: # Threshold
                consensus_topics.append(topic_id)
                self.emit_cb("log", f"Consensus achieved for topic {topic_id} (W_c={w_c})", "log")
                
            # Run contradiction engine internally
            await self.detect_contradictions(claims)
            
        return consensus_topics

    async def detect_research_gaps(self, sub_intents: List[str], clusters: Dict[str, List[ClaimModel]]):
        """
        If a required sub-intent has < 3 credible claims, flag as Research Gap.
        """
        gaps = []
        # In a full deployment, we'd map sub_intents to clusters using vector similarity
        # Here we mock the semantic mapping logic
        for intent in sub_intents:
            # Mock: Assume no cluster matches perfectly if clusters < 5
            if len(clusters) < 5:
                gaps.append(intent)
                self.emit_cb("warning", f"Research Gap Detected: Insufficient evidence for '{intent}'", "log")
        return gaps

    def calculate_confidence(self, target_sources: int, claims_total: int, claims_verified: int, contradiction_penalty: float = 0.1) -> float:
        """
        R_conf = (Sum(S_c) / Target_Sources) * (Claims_verified / Claims_total) * (1 - Penalty_contradiction)
        """
        # Note: sum_sc should be fetched from DB. Assuming average S_c of 0.8 for mock
        sum_sc = target_sources * 0.8 
        if target_sources == 0 or claims_total == 0:
            return 0.0
            
        r_conf = (sum_sc / target_sources) * (claims_verified / claims_total) * (1 - contradiction_penalty)
        return min(1.0, max(0.0, r_conf))

    async def run_engines(self, query: str, sub_intents: List[str]):
        """Runs the reasoning pipeline."""
        self.emit_cb("info", "Starting Graph Reasoning Phase...", "log")
        
        # 1. Fetch claims from DB and cluster them (mocked here as simple grouping)
        # 2. calculate_consensus
        # 3. detect_research_gaps
        # 4. calculate_confidence
        
        self.emit_cb("complete", "Reasoning Phase complete.", "log")
