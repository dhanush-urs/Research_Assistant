import numpy as np
from typing import List, Dict, Set
from models.schemas import (
    EvidenceGraphOutput,
    ConsensusFinding,
    EmergingFinding,
    DisputedFinding,
    ConsensusOutput
)

def run_consensus_engine(graph: EvidenceGraphOutput) -> ConsensusOutput:
    """
    Phase 5, 6, 8: Consensus Engine, Confidence Calibration, Contradiction Detection.
    Algorithmically processes the Evidence Graph to produce robust findings.
    """
    
    # Fast lookup dictionaries
    source_map = {s.id: s for s in graph.source_nodes}
    claim_map = {c.id: c for c in graph.claim_nodes}
    topic_map = {t.id: t for t in graph.topic_nodes}
    
    # Adjacency lists
    topic_to_claims: Dict[str, List[str]] = {t.id: [] for t in graph.topic_nodes}
    claim_to_sources: Dict[str, Dict[str, Set[str]]] = {
        c.id: {"SUPPORTS": set(), "CONTRADICTS": set()} for c in graph.claim_nodes
    }
    
    for edge in graph.edges:
        if edge.relationship == "BELONGS_TO":
            if edge.target_id in topic_to_claims:
                topic_to_claims[edge.target_id].append(edge.source_id)
        elif edge.relationship in ["SUPPORTS", "CONTRADICTS"]:
            if edge.target_id in claim_to_sources:
                claim_to_sources[edge.target_id][edge.relationship].add(edge.source_id)
                
    consensus = []
    emerging = []
    disputed = []
    
    for topic_id, claim_ids in topic_to_claims.items():
        if not claim_ids or topic_map[topic_id].name == "Uncategorized Claims":
            continue
            
        topic = topic_map[topic_id]
        
        # Aggregate evidence for this topic cluster
        all_supporting_srcs: Set[str] = set()
        all_contradicting_srcs: Set[str] = set()
        all_claims = []
        
        for c_id in claim_ids:
            all_claims.append(claim_map[c_id].text)
            all_supporting_srcs.update(claim_to_sources[c_id]["SUPPORTS"])
            all_contradicting_srcs.update(claim_to_sources[c_id]["CONTRADICTS"])
            
        # Determine actual sources
        supporting_urls = [source_map[sid].url for sid in all_supporting_srcs if sid in source_map]
        contradicting_urls = [source_map[sid].url for sid in all_contradicting_srcs if sid in source_map]
        
        total_sources = len(all_supporting_srcs) + len(all_contradicting_srcs)
        if total_sources == 0:
            continue
            
        # Phase 6: Confidence Calibration
        # Formula: 0.20*SQ + 0.20*SD + 0.20*CS + 0.15*EV - Contradictions
        # SQ: Average Source Quality
        sq_scores = [source_map[sid].quality_score for sid in all_supporting_srcs if sid in source_map]
        avg_sq = sum(sq_scores) / len(sq_scores) if sq_scores else 0.0
        
        # SD: Source Diversity (count of distinct domains)
        domains = {source_map[sid].domain for sid in all_supporting_srcs if sid in source_map}
        diversity_score = min(100.0, len(domains) * 20.0) # 5 domains = 100%
        
        # CS: Consensus Strength (% of supporting vs total)
        consensus_strength = (len(all_supporting_srcs) / total_sources) * 100.0 if total_sources > 0 else 0.0
        
        # EV: Evidence Volume
        evidence_volume = min(100.0, len(all_supporting_srcs) * 10.0) # 10 sources = 100%
        
        # Contradiction Penalty
        contradiction_penalty = min(50.0, len(all_contradicting_srcs) * 15.0)
        
        # We assume Verification Rate is handled upstream (only verified claims enter the graph).
        # We assign the remaining 25% to the base verification state.
        raw_confidence = (
            25.0 + # Verification Rate baseline
            0.20 * avg_sq +
            0.20 * diversity_score +
            0.20 * consensus_strength +
            0.15 * evidence_volume -
            contradiction_penalty
        )
        final_confidence = max(0.0, min(100.0, raw_confidence))
        
        explanation = (
            f"Calculated from: Avg Source Quality ({avg_sq:.1f}) | "
            f"Diversity ({len(domains)} domains) | "
            f"Consensus ({consensus_strength:.1f}%) | "
            f"Volume ({len(all_supporting_srcs)} sources) | "
            f"Penalty (-{contradiction_penalty:.1f} for {len(all_contradicting_srcs)} contradictions)."
        )
        
        # Phase 8: Contradiction Detection & Categorization
        # Finding text represents the cluster
        finding_text = all_claims[0] if all_claims else topic.name
        if len(all_claims) > 1:
            finding_text = f"Consensus finding derived from '{topic.name}': {finding_text} (and {len(all_claims)-1} related claims)."
            
        base_finding_dict = {
            "finding": finding_text,
            "confidence": round(final_confidence, 1),
            "confidence_explanation": explanation,
            "supporting_sources": supporting_urls,
            "contradicting_sources": contradicting_urls,
            "supporting_claims": all_claims
        }
        
        if len(all_contradicting_srcs) > 0 and len(all_supporting_srcs) > 0:
            if consensus_strength > 65.0:
                base_finding_dict["resolution_status"] = "Partial Contradiction"
                base_finding_dict["opposing_evidence"] = f"{len(all_contradicting_srcs)} sources challenge this claim."
                disputed.append(DisputedFinding(**base_finding_dict))
            else:
                base_finding_dict["resolution_status"] = "Direct Contradiction"
                base_finding_dict["opposing_evidence"] = f"Strongly disputed by {len(all_contradicting_srcs)} sources."
                disputed.append(DisputedFinding(**base_finding_dict))
                
        elif len(all_supporting_srcs) >= 3:
            consensus.append(ConsensusFinding(**base_finding_dict))
        else:
            emerging.append(EmergingFinding(**base_finding_dict))
            
    # Sort findings by confidence
    consensus.sort(key=lambda x: x.confidence, reverse=True)
    emerging.sort(key=lambda x: x.confidence, reverse=True)
    disputed.sort(key=lambda x: x.confidence, reverse=True)
    
    return ConsensusOutput(
        consensus_findings=consensus,
        emerging_findings=emerging,
        disputed_findings=disputed,
        total_findings=len(consensus) + len(emerging) + len(disputed)
    )
