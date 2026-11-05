import asyncio
import numpy as np
from typing import List, Dict, Set
from models.schemas import (
    EvidenceGraphOutput,
    ConsensusFinding,
    EmergingFinding,
    DisputedFinding,
    ConsensusOutput
)
from llm import get_llm
from langchain_core.messages import HumanMessage
from config import settings
from utils.parser import safe_parse_json

llm = get_llm("RESEARCH_SYNTHESIS", temperature=0.1)

async def run_consensus_engine(graph: EvidenceGraphOutput) -> ConsensusOutput:
    """
    Phase 5, 6, 8: Consensus Engine, Confidence Calibration, Contradiction Detection.
    Algorithmically processes the Evidence Graph and uses an LLM to synthesize robust findings.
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
                
    clusters_to_synthesize = []
    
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
            
        supporting_urls = [source_map[sid].url for sid in all_supporting_srcs if sid in source_map]
        contradicting_urls = [source_map[sid].url for sid in all_contradicting_srcs if sid in source_map]
        
        total_sources = len(all_supporting_srcs) + len(all_contradicting_srcs)
        if total_sources == 0:
            continue
            
        # Confidence Calibration
        sq_scores = [source_map[sid].quality_score for sid in all_supporting_srcs if sid in source_map]
        avg_sq = sum(sq_scores) / len(sq_scores) if sq_scores else 0.0
        
        domains = {source_map[sid].domain for sid in all_supporting_srcs if sid in source_map}
        domain_count = len(domains)
        supporting_count = len(all_supporting_srcs)
        
        # 1. Evidence Strength
        evidence_strength = min(100.0, supporting_count * 25.0)
        
        # 2. Source Diversity
        diversity_score = min(100.0, domain_count * 33.3)
        
        # 3. Source Quality
        # avg_sq is already 0-100
        
        # 4. Reproducibility
        academic_types = {"academic", "journal", "pdf", "book"}
        academic_count = 0
        other_count = 0
        for sid in all_supporting_srcs:
            if sid in source_map:
                s = source_map[sid]
                if s.is_peer_reviewed or s.source_type.lower() in academic_types or s.domain.endswith(".edu"):
                    academic_count += 1
                else:
                    other_count += 1
        reproducibility = min(100.0, (academic_count * 50.0) + (other_count * 10.0))
        
        # 5. Freshness
        import re
        import datetime
        current_year = datetime.datetime.now().year
        freshness_scores = []
        for sid in all_supporting_srcs:
            if sid in source_map:
                s = source_map[sid]
                # Extract 4 digit year starting with 20 from publication_date or url
                match = re.search(r'\b(20[0-2][0-9])\b', str(getattr(s, "publication_date", "unknown")) + " " + s.url)
                if match:
                    year = int(match.group(1))
                    age = max(0, current_year - year)
                    freshness_scores.append(max(0, 100 - (age * 10)))
                else:
                    freshness_scores.append(50.0)
        freshness = sum(freshness_scores) / len(freshness_scores) if freshness_scores else 50.0
        
        # 6. Agreement Rate
        agreement_rate = (supporting_count / total_sources) * 100.0 if total_sources > 0 else 0.0
        
        # Multiplicative Model
        base_score = (
            0.30 * evidence_strength +
            0.20 * avg_sq +
            0.20 * diversity_score +
            0.10 * reproducibility +
            0.10 * freshness +
            0.10 * agreement_rate
        )
        
        # Gating Rules
        if supporting_count < 1:
            base_score = min(base_score, 30.0)
        elif supporting_count < 2 or domain_count < 2:
            base_score = min(base_score, 50.0)
            
        final_confidence = min(base_score, agreement_rate + 10.0)
        final_confidence = max(0.0, min(100.0, final_confidence))
        
        explanation = (
            f"Strength: {evidence_strength:.1f} | "
            f"Quality: {avg_sq:.1f} | "
            f"Diversity: {diversity_score:.1f} | "
            f"Reproducibility: {reproducibility:.1f} | "
            f"Freshness: {freshness:.1f} | "
            f"Agreement: {agreement_rate:.1f}%"
        )
        
        clusters_to_synthesize.append({
            "topic": topic.name,
            "claims": all_claims,
            "confidence": round(final_confidence, 1),
            "explanation": explanation,
            "supporting_urls": supporting_urls,
            "contradicting_urls": contradicting_urls,
            "supporting_count": supporting_count,
            "contradicting_count": len(all_contradicting_srcs),
            "consensus_strength": agreement_rate
        })

    async def synthesize_cluster(cluster):
        topic_name = cluster["topic"]
        claims_text = "\n".join([f"- {c}" for c in cluster["claims"]])
        
        prompt = f"""You are an elite research synthesizer analyzing verified claims about '{topic_name}'.
        
Claims:
{claims_text}

Task 1: Synthesize these claims into a single, cohesive, highly factual finding paragraph (2-4 sentences). Do NOT hallucinate.
Task 2: Determine the overarching relationship of these claims based on the following taxonomy:
- "Contradiction": Claims share the SAME subject, SAME metric, and SAME context, but reach OPPOSITE conclusions.
- "Trade-off": Claims describe a balance, compromise, or conditional state (e.g., higher accuracy but lower speed).
- "Mixed Evidence": Claims reach different results due to different contexts, methodologies, or conditions.
- "Consensus": Claims generally agree or are complementary.

Output valid JSON ONLY matching this schema:
{{
  "finding": "synthesized text",
  "relationship": "Contradiction|Trade-off|Mixed Evidence|Consensus",
  "explanation": "Brief 1 sentence explanation of why this relationship applies."
}}"""
        
        try:
            res = await llm.ainvoke([HumanMessage(content=prompt)])
            data = safe_parse_json(res.content)
            finding_text = data.get("finding", cluster["claims"][0] if cluster["claims"] else topic_name).strip()
            relationship = data.get("relationship", "Consensus")
            explanation = data.get("explanation", "Algorithmically synthesized.")
        except Exception:
            finding_text = cluster["claims"][0] if cluster["claims"] else topic_name
            if len(cluster["claims"]) > 1:
                finding_text = f"Consensus finding derived from '{topic_name}': {finding_text} (and {len(cluster['claims'])-1} related claims)."
            relationship = "Consensus"
            explanation = "Fallback synthesis"
        
        return cluster, finding_text, relationship, explanation
        
    tasks = [synthesize_cluster(c) for c in clusters_to_synthesize]
    synthesis_results = await asyncio.gather(*tasks) if tasks else []
    
    consensus = []
    emerging = []
    disputed = []
    
    for cluster, finding_text, relationship, explanation in synthesis_results:
        # VALIDATION GATE
        total_sources = cluster["supporting_count"] + cluster["contradicting_count"]
        confidence = cluster["confidence"]
        
        if total_sources < 2 or confidence < 40.0:
            continue
            
        # Determine Severity
        if confidence >= 80.0:
            severity = "Critical"
        elif confidence >= 60.0:
            severity = "High"
        elif confidence >= 40.0:
            severity = "Medium"
        else:
            severity = "Low"
            
        base_finding_dict = {
            "finding": finding_text,
            "confidence": confidence,
            "confidence_explanation": cluster["explanation"],
            "supporting_sources": cluster["supporting_urls"],
            "contradicting_sources": cluster["contradicting_urls"],
            "supporting_claims": cluster["claims"],
            "severity": severity
        }
        
        if cluster["contradicting_count"] > 0 and cluster["supporting_count"] > 0:
            if relationship == "Contradiction":
                base_finding_dict["resolution_status"] = "Contradiction"
                base_finding_dict["opposing_evidence"] = explanation
                disputed.append(DisputedFinding(**base_finding_dict))
            elif relationship == "Trade-off":
                base_finding_dict["resolution_status"] = "Trade-off"
                base_finding_dict["opposing_evidence"] = explanation
                disputed.append(DisputedFinding(**base_finding_dict))
            elif relationship == "Mixed Evidence":
                base_finding_dict["resolution_status"] = "Mixed Evidence"
                base_finding_dict["opposing_evidence"] = explanation
                disputed.append(DisputedFinding(**base_finding_dict))
            else:
                # LLM overruled the heuristic and decided it's Consensus
                base_finding_dict["resolution_status"] = "Consensus"
                if cluster["supporting_count"] >= 3:
                    consensus.append(ConsensusFinding(**base_finding_dict))
                else:
                    emerging.append(EmergingFinding(**base_finding_dict))
                
        elif cluster["supporting_count"] >= 3:
            consensus.append(ConsensusFinding(**base_finding_dict))
        else:
            emerging.append(EmergingFinding(**base_finding_dict))
            
    consensus.sort(key=lambda x: x.confidence, reverse=True)
    emerging.sort(key=lambda x: x.confidence, reverse=True)
    disputed.sort(key=lambda x: x.confidence, reverse=True)
    
    return ConsensusOutput(
        consensus_findings=consensus,
        emerging_findings=emerging,
        disputed_findings=disputed,
        total_findings=len(consensus) + len(emerging) + len(disputed)
    )
