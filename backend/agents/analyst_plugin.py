"""
Analyst Agent Plugin for Research OS.

Migrated from the original analyst.py to use the AgentPlugin interface.
"""

import asyncio
import time
from typing import Dict, Any, Optional, Callable
from datetime import datetime

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import (
    AnalystOutput,
    ConsensusOutput,
    EvidenceGraphOutput,
    AnalystLLMOutput
)
from config import settings
from utils.parser import safe_parse_json
from utils.retries import with_retries
from llm import get_llm
from langchain_core.messages import HumanMessage


class AnalystAgent(AgentPlugin):
    """
    Analyst agent plugin for Research OS.
    
    Performs meta-analysis on consensus findings to extract trends, gaps, and insights.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._llm = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return analyst agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Analyst",
            version="2.0.0",
            description="Research analyst that performs meta-analysis on consensus findings",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS],
            capabilities={
                "meta_analysis": True,
                "trend_extraction": True,
                "gap_identification": True,
                "insight_generation": True
            },
            tags=["analysis", "trends", "insights"]
        )
    
    async def initialize(self) -> None:
        """Initialize the analyst agent"""
        self._llm = get_llm("RESEARCH_SYNTHESIS", temperature=0.3)
        
        # Create fallback output
        self._fallback_output = AnalystOutput(
            consensus_findings=[],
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
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the analyst agent"""
        self._llm = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check analyst agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate analyst agent state"""
        return self._llm is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return analyst agent capabilities"""
        return {
            "meta_analysis": True,
            "trend_extraction": True,
            "gap_identification": True,
            "insight_generation": True,
            "max_findings": 10
        }
    
    async def dependencies(self) -> list:
        """Return analyst agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """Plan execution strategy for the given input"""
        consensus_output = input_data.context.get("consensus")
        
        if consensus_output:
            findings_count = consensus_output.get("total_findings", 0)
        else:
            findings_count = 0
        
        return {
            "strategy": "llm_analysis",
            "estimated_duration": 60,
            "requires_llm": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """Execute the analyst agent's primary function"""
        start_time = datetime.utcnow()
        
        try:
            # Extract consensus output from context
            consensus_output = input_data.context.get("consensus")
            if not consensus_output:
                raise ValueError("No consensus output provided in context")
            
            # Convert to proper type if it's a dict
            if isinstance(consensus_output, dict):
                consensus_output = ConsensusOutput(**consensus_output)
            
            # Call the original run_analyst logic
            result = await run_analyst(
                None,  # graph parameter not used in current implementation
                consensus_output,
                self._emit_callback or (lambda *args, **kwargs: None)
            )
            
            elapsed = (datetime.utcnow() - start_time).total_seconds()
            
            return AgentOutput(
                result=result.model_dump(),
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "emerging_trends": len(result.emerging_trends),
                    "research_gaps": len(result.research_gaps),
                    "unique_insights": len(result.unique_insights),
                    "average_confidence": result.average_confidence,
                    "is_partial": result.is_partial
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
        # For analyst, resume is same as execute since it's stateless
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
            state={},  # Analyst is stateless
            progress=1.0,
            status=self._status
        )


async def run_analyst(
    graph: EvidenceGraphOutput,
    consensus: ConsensusOutput,
    emit_cb: Callable
) -> AnalystOutput:
    """
    Original run_analyst function for compatibility.
    
    This function is preserved for backward compatibility with existing code.
    """
    start = time.time()
    
    total_findings = consensus.total_findings
    
    # Average confidence of consensus findings
    confidences = [f.confidence for f in consensus.consensus_findings]
    avg_conf = sum(confidences) / len(confidences) if confidences else 0.0
    
    emit_cb("running", f"Analyst: 0/{total_findings} findings being analyzed", "progress", metrics={"confidence": avg_conf})
    
    if total_findings == 0:
        emit_cb("error", "No consensus findings to analyze.", "log")
        return AnalystOutput(
            consensus_findings=[],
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
    
    llm = get_llm("RESEARCH_SYNTHESIS", temperature=0.3)
    
    async def fetch_analysis():
        response = await asyncio.wait_for(llm.ainvoke([HumanMessage(content=prompt)]), timeout=60.0)
        return response.content
    
    try:
        content = await with_retries(fetch_analysis, max_retries=3, base_delay=1)
        output_data = safe_parse_json(content)
    except Exception as e:
        emit_cb("error", f"Analyst LLM error: {str(e)[:50]}", "log")
        is_partial = True
    
    if is_partial:
        emit_cb("error", "Analyst failed to complete meta-analysis. Degraded confidence mode active.", "log")
    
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
        verification_coverage=0.0
    )
