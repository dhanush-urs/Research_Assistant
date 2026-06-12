import asyncio
import time
from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import (
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    AnalystLLMOutput
)
from config import settings
import json

llm = get_llm(settings.analyst_model, temperature=0.3)

async def run_analyst(
    graph: EvidenceGraphOutput,
    consensus: ConsensusOutput,
    emit_cb
) -> AnalystOutput:
    """
    Phase 10: Analyst Resilience.
    Only generates meta-analysis (Trends, Gaps). Findings are strictly deterministic.
    """
    start = time.time()
    
    total_findings = consensus.total_findings
    emit_cb("running", f"Analyst: 0/{total_findings} findings being analyzed", "progress")
    
    if total_findings == 0:
        emit_cb("error", "No consensus findings to analyze.", "log")
        return AnalystOutput(
            consensus_findings=[], # Handled by Writer directly from consensus output
            conflicting_findings=[],
            emerging_trends=[],
            research_gaps=["Insufficient evidence formed no clusters."],
            unique_insights=[],
            future_predictions=[],
            high_confidence_conclusions=[],
            average_confidence=0.0,
            is_partial=True,
            verification_coverage=0.0
        )

    # Format findings for LLM to extract trends
    findings_text = ""
    for idx, f in enumerate(consensus.consensus_findings[:10]):
        findings_text += f"[CONSENSUS {idx+1}] {f.finding} (Confidence: {f.confidence}%)\n"
    for idx, f in enumerate(consensus.emerging_findings[:5]):
        findings_text += f"[EMERGING {idx+1}] {f.finding} (Confidence: {f.confidence}%)\n"
    for idx, f in enumerate(consensus.disputed_findings[:5]):
        findings_text += f"[DISPUTED {idx+1}] {f.finding} | Resolution: {f.resolution_status}\n"
        
    prompt = f"""You are a research analyst. Review the following algorithmically generated findings and extract high-level insights.

Rules:
- Do NOT restate the findings.
- Extract patterns, trends, gaps, and extrapolations.
- Base everything ONLY on the provided findings.
- Output valid JSON ONLY.

{{
  "emerging_trends": ["string"],
  "research_gaps": ["string"],
  "unique_insights": ["string"],
  "future_predictions": ["string"],
  "high_confidence_conclusions": ["string"]
}}

Findings:
{findings_text}
"""
    
    is_partial = False
    output_data = {}
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            response = await asyncio.wait_for(llm.ainvoke([HumanMessage(content=prompt)]), timeout=60.0)
            content = response.content.replace("```json", "").replace("```", "").strip()
            output_data = json.loads(content)
            break
        except asyncio.TimeoutError:
            emit_cb("error", f"Analyst timeout (attempt {attempt+1})", "log")
            if attempt == max_retries - 1:
                is_partial = True
        except Exception as e:
            emit_cb("error", f"Analyst LLM error: {str(e)[:50]}", "log")
            if "429" in str(e) or "quota" in str(e).lower():
                await asyncio.sleep(2 ** attempt)
            elif attempt == max_retries - 1:
                is_partial = True

    if is_partial:
        emit_cb("error", "Analyst failed to complete meta-analysis. Degraded confidence mode active.", "log")
        
    # Average confidence of consensus findings
    confidences = [f.confidence for f in consensus.consensus_findings]
    avg_conf = sum(confidences) / len(confidences) if confidences else 0.0
    
    # We leave consensus_findings and conflicting_findings empty here 
    # because the Writer will pull them directly from the ConsensusOutput.
    return AnalystOutput(
        consensus_findings=[], 
        conflicting_findings=[],
        emerging_trends=output_data.get("emerging_trends", []) if not is_partial else ["Analysis degraded due to provider limits."],
        research_gaps=output_data.get("research_gaps", []) if not is_partial else ["Analysis degraded due to provider limits."],
        unique_insights=output_data.get("unique_insights", []),
        future_predictions=output_data.get("future_predictions", []),
        high_confidence_conclusions=output_data.get("high_confidence_conclusions", []),
        average_confidence=avg_conf,
        is_partial=is_partial,
        verification_coverage=0.0 # Computed in validation_gate_node
    )
