import time
from typing import TypedDict, List, Dict, Any
from langgraph.graph import StateGraph, START, END
import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
from models.schemas import PlannerOutput, MapperOutput, SearchOutput, ExtractorOutput, AnalystOutput, SessionMetadata, FactCheckOutput, EvidenceOutput, ClaimVerificationOutput, IntentOutput, ClaimExtractionOutput, ClusteredEvidenceOutput, EvidenceGraphOutput, ConsensusOutput
import traceback

class ResearchState(TypedDict):
    session_id: str
    query: str
    intent: dict
    planner: dict
    mapper: dict
    sources: dict
    extraction: dict
    fact_check: dict
    extracted_claims: dict
    claims: dict
    evidence: dict
    clustered_evidence: dict
    evidence_graph: dict
    consensus: dict
    analysis: dict
    session_metrics: dict
    report: str
    progress: List[str]
    logs: List[str]
    event_queue: asyncio.Queue

def handle_node_error(e: Exception, agent: str, state: ResearchState):
    err_str = str(e)
    tb_str = traceback.format_exc()
    if isinstance(e, asyncio.TimeoutError):
        msg = f"{agent} timed out after maximum allowed duration.\n\n{tb_str}"
    elif "Insufficient evidence collected" in err_str:
        msg = f"Extraction failed: insufficient extractable content from sources.\n\n{tb_str}"
    elif "INSUFFICIENT EVIDENCE FOR HIGH-CONFIDENCE RESEARCH" in err_str:
        msg = f"INSUFFICIENT EVIDENCE FOR HIGH-CONFIDENCE RESEARCH\n\n{tb_str}"
    else:
        msg = f"{err_str}\n\n{tb_str}"
    
    emit_event(state, agent, "error", msg, type_="error")
    state["report"] = msg
    raise Exception(msg)

def emit_event(state: ResearchState, agent: str, status: str, message: str, type_: str = "progress", **kwargs):
    event = {
        "type": type_,
        "agent": agent,
        "status": status,
        "message": message,
        "timestamp": datetime.utcnow().isoformat(),
        **kwargs
    }
    if type_ == "log":
        state["logs"].append(f"[{event['timestamp']}] {agent}: {message}")
    else:
        state["progress"].append(message)
    try:
        state["event_queue"].put_nowait(event)
    except Exception:
        pass

async def planner_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "planner", "log", "PLANNER_STARTED", type_="log")
    emit_event(state, "planner", "running", "Planning research strategy...")
    try:
        from agents.planner import run_planner
        result = await asyncio.wait_for(run_planner(state["query"]), timeout=30.0)
        planner_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "planner.json", "w") as f:
            json.dump(planner_dict, f, indent=2)
            
        emit_event(state, "planner", "log", "PLANNER_COMPLETED", type_="log")
        emit_event(state, "planner", "complete", f"Planned {len(result.tasks)} tasks", metrics={"duration": int(time.time()-t0)})
        return {"planner": planner_dict}
    except Exception as e:
        handle_node_error(e, "planner", state)

async def intent_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "intent_resolver", "running", "Resolving topic intent...")
    try:
        from agents.intent_resolver import run_intent_resolver
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "intent_resolver", status, msg, type_=ev_type, **kwargs)
            
        result = await asyncio.wait_for(run_intent_resolver(state["query"], cb), timeout=30.0)
        intent_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "intent.json", "w") as f:
            json.dump(intent_dict, f, indent=2)
            
        emit_event(state, "intent_resolver", "complete", f"Resolved to: {result.resolved_topic}", metrics={"duration": int(time.time()-t0)})
        return {"intent": intent_dict}
    except Exception as e:
        handle_node_error(e, "intent_resolver", state)

async def mapper_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "mapper", "log", "MAPPER_STARTED", type_="log")
    emit_event(state, "mapper", "running", "Mapping research subtopics...")
    try:
        from agents.research_mapper import run_mapper
        intent_out = IntentOutput(**state["intent"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "mapper", status, msg, type_=ev_type, **kwargs)
            
        result = await asyncio.wait_for(run_mapper(intent_out, cb), timeout=60.0)
        mapper_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "mapper.json", "w") as f:
            json.dump(mapper_dict, f, indent=2)
            
        emit_event(state, "mapper", "complete", f"Generated {len(result.subtopics)} subtopics", metrics={"duration": int(time.time()-t0)})
        return {"mapper": mapper_dict}
    except Exception as e:
        handle_node_error(e, "mapper", state)

async def search_node(state: ResearchState) -> dict:
    emit_event(state, "search", "log", "SEARCH_STARTED", type_="log")
    emit_event(state, "search", "running", "Gathering sources...")
    try:
        from agents.search import run_search
        mapper_out = MapperOutput(**state["mapper"])
        planner_out = PlannerOutput(**state["planner"])
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "search", status, msg, type_=ev_type, **kwargs)
            
        result = await asyncio.wait_for(run_search(mapper_out, planner_out, cb), timeout=120.0)
        sources_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "sources.json", "w") as f:
            json.dump(sources_dict, f, indent=2)
            
        emit_event(state, "search", "complete", f"Found {len(result.sources)} sources", metrics={
            "duration": result.duration,
            "sources_found": len(result.sources),
            "sources_filtered": getattr(result, 'filtered_count', 0)
        })
        emit_event(state, "search", "info", f"Found {len(result.sources)} sources", type_="log")
        return {"sources": sources_dict}
    except Exception as e:
        handle_node_error(e, "search", state)

async def extractor_node(state: ResearchState) -> dict:
    emit_event(state, "extractor", "log", "EXTRACTOR_STARTED", type_="log")
    emit_event(state, "extractor", "running", "Starting extraction...")
    try:
        from agents.extractor import run_extractor
        search_out = SearchOutput(**state["sources"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "extractor", status, msg, type_=ev_type, **kwargs)
            
        result = await asyncio.wait_for(run_extractor(search_out.sources, cb), timeout=180.0)
        ext_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        
        with open(run_dir / "documents.json", "w") as f:
            json.dump(ext_dict, f, indent=2)
            
        metadata = SessionMetadata(
            session_id=state["session_id"],
            query=state["query"],
            created_at=datetime.utcnow().isoformat(),
            total_documents=result.total_attempted,
            total_words=result.total_words_extracted,
            successful_extractions=result.total_successful,
            failed_extractions=result.total_attempted - result.total_successful
        )
        with open(run_dir / "metadata.json", "w") as f:
            json.dump(metadata.model_dump(), f, indent=2)
            
        if result.total_words_extracted < 1000:
            raise Exception("Insufficient evidence collected.")
            
        emit_event(state, "extractor", "complete", f"Extracted {result.total_words_extracted} words from {result.total_successful} sources", metrics={
            "duration": result.duration,
            "words_extracted": result.total_words_extracted
        })
        return {"extraction": ext_dict}
    except Exception as e:
        handle_node_error(e, "extractor", state)

async def fact_checker_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "fact_checker", "running", "Fact checking sources...")
    try:
        from agents.fact_checker import run_fact_checker
        ext_out = ExtractorOutput(**state["extraction"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "fact_checker", status, msg, type_=ev_type, **kwargs)
            
        result = await asyncio.wait_for(run_fact_checker(ext_out, cb), timeout=120.0)
        fact_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "fact_check_results.json", "w") as f:
            json.dump(fact_dict, f, indent=2)
            
        emit_event(state, "fact_checker", "complete", f"Average quality: {int(result.average_quality_score)}, {result.duplicates_removed} duplicates removed", metrics={"duration": int(time.time()-t0)})
        return {"fact_check": fact_dict}
    except Exception as e:
        handle_node_error(e, "fact_checker", state)

async def claim_extractor_node(state: ResearchState) -> dict:
    emit_event(state, "claim_extractor", "running", "Extracting claims...")
    try:
        from agents.claim_extractor import run_claim_extractor
        fc_out = FactCheckOutput(**state["fact_check"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "claim_extractor", status, msg, type_=ev_type, **kwargs)
            
        result = await asyncio.wait_for(run_claim_extractor(fc_out, cb), timeout=120.0)
        claims_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "extracted_claims.json", "w") as f:
            json.dump(claims_dict, f, indent=2)
            
        if result.total_extracted < 5:
            raise Exception("INSUFFICIENT EVIDENCE FOR HIGH-CONFIDENCE RESEARCH")
            
        emit_event(state, "claim_extractor", "complete", f"Extracted {result.total_extracted} claims", metrics={
            "duration": result.duration,
            "claims_extracted": result.total_extracted
        })
        return {"extracted_claims": claims_dict}
    except Exception as e:
        handle_node_error(e, "claim_extractor", state)

async def claim_verifier_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "claim_verifier", "running", "Verifying claims...")
    try:
        from agents.claim_verifier import run_claim_verifier
        fc_out = FactCheckOutput(**state["fact_check"])
        claims_out = ClaimExtractionOutput(**state["extracted_claims"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "claim_verifier", status, msg, type_=ev_type, **kwargs)
            
        result = await asyncio.wait_for(run_claim_verifier(fc_out, claims_out, cb), timeout=120.0)
        claims_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "verified_claims.json", "w") as f:
            json.dump(claims_dict, f, indent=2)
            
        if len(result.verified_claims) < 5:
            raise Exception("INSUFFICIENT EVIDENCE FOR HIGH-CONFIDENCE RESEARCH")
            
        emit_event(state, "claim_verifier", "complete", f"Verified {len(result.verified_claims)} claims", metrics={
            "duration": int(time.time()-t0),
            "claims_verified": len(result.verified_claims)
        })
        return {"claims": claims_dict}
    except Exception as e:
        handle_node_error(e, "claim_verifier", state)


async def evidence_graph_builder_node(state: ResearchState) -> dict:
    t0 = time.time()
    emit_event(state, "system", "info", "Transition: Claim Verifier -> Evidence Graph Builder", type_="log")
    emit_event(state, "evidence_graph", "running", "Building evidence graph and topic clusters...")
    try:
        from agents.evidence_graph import run_evidence_graph_builder
        claims_out = ClaimVerificationOutput(**state["claims"])
        fc_out = FactCheckOutput(**state["fact_check"])
        
        # Validation
        invalid_docs = 0
        for doc in fc_out.documents:
            missing = [f for f in ["url", "title", "content"] if not getattr(doc, f, None)]
            if missing:
                invalid_docs += 1
                emit_event(state, "system", "warning", f"Schema validation failed for document: missing {missing}", type_="log")
                
        if invalid_docs > 0:
            emit_event(state, "evidence_graph", "warning", f"{invalid_docs} documents failed schema validation.", type_="progress")
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "evidence_graph", status, msg, type_=ev_type, **kwargs)
            
        result = await run_evidence_graph_builder(claims_out, fc_out, cb)
        graph_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "evidence_graph.json", "w") as f:
            json.dump(graph_dict, f, indent=2)
            
        emit_event(state, "evidence_graph", "complete",
                   f"Graph Built: {len(result.claim_nodes)} claims, {len(result.source_nodes)} sources, {len(result.topic_nodes)} topics",
                   metrics={"duration": int(time.time()-t0), "topics": len(result.topic_nodes)})
        return {"evidence_graph": graph_dict}
    except Exception as e:
        import traceback
        traceback.print_exc()
        msg = f"Evidence Graph generation failed: {str(e)[:100]}. Skipping to Analyst."
        emit_event(state, "evidence_graph", "warning", msg, type_="progress")
        emit_event(state, "evidence_graph", "error", str(e), type_="log")
        
        empty_graph = {
            "source_nodes": [],
            "claim_nodes": [],
            "entity_nodes": [],
            "topic_nodes": [],
            "edges": []
        }
        return {"evidence_graph": empty_graph}


async def analyst_node(state: ResearchState) -> dict:
    emit_event(state, "system", "info", "Transition: Evidence Graph Builder -> Analyst", type_="log")
    emit_event(state, "analyst", "log", "ANALYST_STARTED", type_="log")
    emit_event(state, "analyst", "running", "Synthesizing consensus and analyzing findings...")
    try:
        from agents.consensus_engine import run_consensus_engine
        from agents.analyst import run_analyst
        
        graph_out = EvidenceGraphOutput(**state["evidence_graph"])
        
        # 1. Run deterministic consensus engine
        try:
            consensus_out = run_consensus_engine(graph_out)
        except Exception as ce:
            import traceback
            traceback.print_exc()
            emit_event(state, "system", "warning", f"Consensus engine failed: {str(ce)[:100]}. Using empty consensus.", type_="log")
            consensus_out = ConsensusOutput(consensus_findings=[], emerging_findings=[], disputed_findings=[], total_findings=0)

        consensus_dict = consensus_out.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "consensus.json", "w") as f:
            json.dump(consensus_dict, f, indent=2)
            
        emit_event(state, "analyst", "info", f"Extracted {consensus_out.total_findings} algorithmic findings.", type_="log")
        
        # 2. Run Analyst LLM for meta-insights
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "analyst", status, msg, type_=ev_type, **kwargs)
            
        result = await run_analyst(graph_out, consensus_out, cb)
        analysis_dict = result.model_dump()
        
        with open(run_dir / "analysis.json", "w") as f:
            json.dump(analysis_dict, f, indent=2)
            
        if result.is_partial:
            emit_event(state, "analyst", "complete", "Analysis degraded due to provider limits. Fallback engaged.")
        else:
            emit_event(state, "analyst", "complete", "Meta-analysis complete.")
            
        return {"consensus": consensus_dict, "analysis": analysis_dict}
    except Exception as e:
        handle_node_error(e, "analyst", state)

async def validation_gate_node(state: ResearchState) -> dict:
    emit_event(state, "system", "info", "Transition: Analyst -> Validation Gate", type_="log")
    emit_event(state, "system", "running", "Validating data integrity...")
    try:
        metrics = state.get("session_metrics", {})
        
        search_dict = state.get("sources", {})
        extraction_dict = state.get("extraction", {})
        claims_dict = state.get("extracted_claims", {})
        verified_claims_dict = state.get("claims", {})
        consensus_dict = state.get("consensus", {})

        sources_found = len(search_dict.get("sources", []))
        sources_used = extraction_dict.get("total_successful", 0)
        claims_extracted = claims_dict.get("total_extracted", 0)
        claims_verified = len(verified_claims_dict.get("verified_claims", []))
        findings_generated = consensus_dict.get("total_findings", 0)
        
        # Calculate coverage correctly
        if claims_extracted > 0:
            coverage = (claims_verified / claims_extracted) * 100
        else:
            coverage = 0.0
            
        metrics["sources_found"] = sources_found
        metrics["sources_used"] = sources_used
        metrics["claims_extracted"] = claims_extracted
        metrics["claims_verified"] = claims_verified
        metrics["findings_generated"] = findings_generated
        metrics["verification_coverage"] = coverage
        
        emit_event(state, "system", "info", f"Verification Coverage: {coverage:.1f}%", type_="log")
        
        # Consistency Checks
        errors = []
        if sources_used > sources_found:
            errors.append(f"Sources used ({sources_used}) > Sources found ({sources_found})")
        if claims_verified > claims_extracted:
            errors.append(f"Claims verified ({claims_verified}) > Claims extracted ({claims_extracted})")
            
        # We only throw if the pipeline integrity is critically breached (creating data from nowhere).
        if errors:
            err_msg = "Data Integrity Validation Failed: " + ", ".join(errors)
            emit_event(state, "system", "error", err_msg, type_="log")
            raise Exception(err_msg)
            
        return {"session_metrics": metrics}
    except Exception as e:
        handle_node_error(e, "system", state)

async def writer_node(state: ResearchState) -> dict:
    emit_event(state, "system", "info", "Transition: Validation Gate -> Writer", type_="log")
    emit_event(state, "writer", "log", "WRITER_STARTED", type_="log")
    emit_event(state, "writer", "running", "Writing research report...")
    emit_event(state, "writer", "info", "Generating report", type_="log")
    try:
        from agents.writer import run_writer
        intent_out = IntentOutput(**state["intent"])
        planner_out = PlannerOutput(**state["planner"])
        fc_out = FactCheckOutput(**state["fact_check"])
        analyst_out = AnalystOutput(**state["analysis"])
        consensus_out = ConsensusOutput(**state["consensus"])
        graph_out = EvidenceGraphOutput(**state["evidence_graph"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "writer", status, msg, type_=ev_type, **kwargs)
            
        report = await asyncio.wait_for(run_writer(planner_out, fc_out, analyst_out, consensus_out, graph_out, cb), timeout=600.0)
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "report.md", "w") as f:
            f.write(report)
            
        # Phase 12: UI Improvements (Advanced Metrics)
        unique_domains = len({s.domain for s in graph_out.source_nodes})
        avg_confidence = sum(f.confidence for f in consensus_out.consensus_findings) / max(1, len(consensus_out.consensus_findings))
        
        ui_metrics = {
            "source_diversity": f"{unique_domains} distinct domains",
            "evidence_strength": f"{fc_out.average_quality_score:.1f}/100 avg quality",
            "consensus_strength": f"{avg_confidence:.1f}% avg confidence",
            "contradiction_count": len(consensus_out.disputed_findings)
        }
            
        emit_event(state, "writer", "log", "REPORT_COMPLETED", type_="log")
        emit_event(state, "writer", "complete", "Report generation complete")
        emit_event(state, "system", "complete", report, type_="report", 
                   ui_metrics=ui_metrics,
                   analysis_stats=analyst_out.model_dump(), 
                   evidence_stats=graph_out.model_dump())
        return {"report": report}
    except Exception as e:
        handle_node_error(e, "writer", state)

workflow = StateGraph(ResearchState)
workflow.add_node("planner_node", planner_node)
workflow.add_node("intent_node", intent_node)
workflow.add_node("mapper_node", mapper_node)
workflow.add_node("search_node", search_node)
workflow.add_node("extractor_node", extractor_node)
workflow.add_node("fact_checker_node", fact_checker_node)
workflow.add_node("claim_extractor_node", claim_extractor_node)
workflow.add_node("claim_verifier_node", claim_verifier_node)
workflow.add_node("evidence_graph_builder_node", evidence_graph_builder_node)
workflow.add_node("analyst_node", analyst_node)
workflow.add_node("validation_gate_node", validation_gate_node)
workflow.add_node("writer_node", writer_node)

workflow.add_edge(START, "planner_node")
workflow.add_edge("planner_node", "intent_node")
workflow.add_edge("intent_node", "mapper_node")
workflow.add_edge("mapper_node", "search_node")
workflow.add_edge("search_node", "extractor_node")
workflow.add_edge("extractor_node", "fact_checker_node")
workflow.add_edge("fact_checker_node", "claim_extractor_node")
workflow.add_edge("claim_extractor_node", "claim_verifier_node")
workflow.add_edge("claim_verifier_node", "evidence_graph_builder_node")
workflow.add_edge("evidence_graph_builder_node", "analyst_node")
workflow.add_edge("analyst_node", "validation_gate_node")
workflow.add_edge("validation_gate_node", "writer_node")
workflow.add_edge("writer_node", END)

app_graph = workflow.compile()
