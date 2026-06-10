from typing import TypedDict, List, Dict, Any
from langgraph.graph import StateGraph, START, END
import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
from agents.planner import run_planner
from agents.search import run_search
from agents.extractor import run_extractor
from agents.analyst import run_analyst
from agents.writer import run_writer
from models.schemas import PlannerOutput, MapperOutput, SearchOutput, ExtractorOutput, AnalystOutput, SessionMetadata, FactCheckOutput, EvidenceOutput, ClaimVerificationOutput, IntentOutput, ClaimExtractionOutput

class ResearchState(TypedDict):
    session_id: str
    query: str
    intent: dict
    mapper: dict
    sources: dict
    extraction: dict
    fact_check: dict
    extracted_claims: dict
    claims: dict
    evidence: dict
    analysis: dict
    report: str
    progress: List[str]
    logs: List[str]
    event_queue: asyncio.Queue

def handle_node_error(e: Exception, agent: str, state: ResearchState):
    err_str = str(e)
    err_str_lower = err_str.lower()
    if "429" in err_str_lower or "quota" in err_str_lower or "exhausted" in err_str_lower:
        msg = "Gemini quota exceeded"
    else:
        msg = err_str[:200] + ("..." if len(err_str) > 200 else "")
    
    emit_event(state, agent, "error", msg, type_="error")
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

async def intent_node(state: ResearchState) -> dict:
    emit_event(state, "intent_resolver", "running", "Resolving topic intent...")
    try:
        from agents.intent_resolver import run_intent_resolver
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "intent_resolver", status, msg, type_=ev_type, **kwargs)
            
        result = await run_intent_resolver(state["query"], cb)
        intent_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "intent.json", "w") as f:
            json.dump(intent_dict, f, indent=2)
            
        emit_event(state, "intent_resolver", "complete", f"Resolved to: {result.resolved_topic}")
        return {"intent": intent_dict}
    except Exception as e:
        handle_node_error(e, "intent_resolver", state)

async def mapper_node(state: ResearchState) -> dict:
    emit_event(state, "mapper", "running", "Mapping research subtopics...")
    try:
        from agents.research_mapper import run_mapper
        intent_out = IntentOutput(**state["intent"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "mapper", status, msg, type_=ev_type, **kwargs)
            
        result = await run_mapper(intent_out, cb)
        mapper_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "mapper.json", "w") as f:
            json.dump(mapper_dict, f, indent=2)
            
        emit_event(state, "mapper", "complete", f"Generated {len(result.subtopics)} subtopics")
        return {"mapper": mapper_dict}
    except Exception as e:
        handle_node_error(e, "mapper", state)

async def search_node(state: ResearchState) -> dict:
    emit_event(state, "search", "running", "Gathering sources...")
    try:
        mapper_out = MapperOutput(**state["mapper"])
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "search", status, msg, type_=ev_type, **kwargs)
            
        result = await run_search(mapper_out, cb)
        sources_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "sources.json", "w") as f:
            json.dump(sources_dict, f, indent=2)
            
        emit_event(state, "search", "complete", f"Found {len(result.sources)} sources")
        emit_event(state, "search", "info", f"Found {len(result.sources)} sources", type_="log")
        return {"sources": sources_dict}
    except Exception as e:
        handle_node_error(e, "search", state)

async def extractor_node(state: ResearchState) -> dict:
    emit_event(state, "extractor", "running", "Starting extraction...")
    try:
        search_out = SearchOutput(**state["sources"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "extractor", status, msg, type_=ev_type, **kwargs)
            
        result = await run_extractor(search_out.sources, cb)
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
            
        return {"extraction": ext_dict}
    except Exception as e:
        handle_node_error(e, "extractor", state)

async def fact_checker_node(state: ResearchState) -> dict:
    emit_event(state, "fact_checker", "running", "Fact checking sources...")
    try:
        from agents.fact_checker import run_fact_checker
        ext_out = ExtractorOutput(**state["extraction"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "fact_checker", status, msg, type_=ev_type, **kwargs)
            
        result = await run_fact_checker(ext_out, cb)
        fact_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "fact_check_results.json", "w") as f:
            json.dump(fact_dict, f, indent=2)
            
        emit_event(state, "fact_checker", "complete", f"Average quality: {int(result.average_quality_score)}, {result.duplicates_removed} duplicates removed")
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
            
        result = await run_claim_extractor(fc_out, cb)
        claims_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "extracted_claims.json", "w") as f:
            json.dump(claims_dict, f, indent=2)
            
        emit_event(state, "claim_extractor", "complete", f"Extracted {result.total_extracted} claims")
        
        # Report Quality Gate
        if result.total_extracted < 20:
            raise Exception("Research failed due to insufficient evidence (claims < 20).")
            
        return {"extracted_claims": claims_dict}
    except Exception as e:
        handle_node_error(e, "claim_extractor", state)

async def claim_verifier_node(state: ResearchState) -> dict:
    emit_event(state, "claim_verifier", "running", "Verifying claims...")
    try:
        from agents.claim_verifier import run_claim_verifier
        fc_out = FactCheckOutput(**state["fact_check"])
        claims_out = ClaimExtractionOutput(**state["extracted_claims"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "claim_verifier", status, msg, type_=ev_type, **kwargs)
            
        result = await run_claim_verifier(fc_out, claims_out, cb)
        claims_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "verified_claims.json", "w") as f:
            json.dump(claims_dict, f, indent=2)
            
        emit_event(state, "claim_verifier", "complete", f"Verified {len(result.verified_claims)} claims")
        return {"claims": claims_dict}
    except Exception as e:
        handle_node_error(e, "claim_verifier", state)

async def evidence_compressor_node(state: ResearchState) -> dict:
    emit_event(state, "evidence_compressor", "running", "Compressing evidence...")
    try:
        from agents.evidence_compressor import run_evidence_compressor
        fc_out = FactCheckOutput(**state["fact_check"])
        claims_out = ClaimVerificationOutput(**state["claims"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "evidence_compressor", status, msg, type_=ev_type, **kwargs)
            
        result = await run_evidence_compressor(fc_out, claims_out, cb)
        evidence_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "evidence.json", "w") as f:
            json.dump(evidence_dict, f, indent=2)
            
        emit_event(state, "evidence_compressor", "complete", f"Compressed {len(result.documents)} documents")
        return {"evidence": evidence_dict}
    except Exception as e:
        handle_node_error(e, "evidence_compressor", state)

async def analyst_node(state: ResearchState) -> dict:
    emit_event(state, "analyst", "running", "Analyzing sources...")
    emit_event(state, "analyst", "info", "Generating insights", type_="log")
    try:
        ev_out = EvidenceOutput(**state["evidence"])
        fc_out = FactCheckOutput(**state["fact_check"])
        cl_out = ClaimVerificationOutput(**state["claims"])
        
        def cb(status, msg, ev_type="progress", **kwargs):
            emit_event(state, "analyst", status, msg, type_=ev_type, **kwargs)
            
        try:
            result = await run_analyst(ev_out, fc_out, cl_out, cb)
        except Exception as e:
            err = str(e).lower()
            if "429" in err or "quota" in err or "exhausted" in err:
                emit_event(state, "analyst", "error", "Gemini quota exceeded", type_="error")
                emit_event(state, "system", "info", "Switching to fallback mode...", type_="log")
                from agents.fallback_analyst import run_fallback_analyst
                result = run_fallback_analyst(ev_out, fc_out, cl_out, cb)
            else:
                raise e
                
        analysis_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "analysis.json", "w") as f:
            json.dump(analysis_dict, f, indent=2)
            
        emit_event(state, "analyst", "complete", f"Generated {len(result.consensus_findings)} consensus findings")
        
        # Report Quality Gate
        if len(result.consensus_findings) + len(result.conflicting_findings) < 5:
            raise Exception("Research failed due to insufficient findings (< 5).")
            
        return {"analysis": analysis_dict}
    except Exception as e:
        handle_node_error(e, "analyst", state)

async def writer_node(state: ResearchState) -> dict:
    emit_event(state, "writer", "running", "Writing research report...")
    emit_event(state, "writer", "info", "Generating report", type_="log")
    try:
        # Planner uses only query now (wait, we didn't update planner_node)
        # Let's mock planner output since we bypass planner in edge config or we still use planner?
        # Actually, let's keep planner but maybe pass the query. Wait, planner might not be needed if we use intent_resolver.
        # But we still need `research_goal`. Let's just create a PlannerOutput from IntentOutput.
        
        intent_out = IntentOutput(**state["intent"])
        planner_out = PlannerOutput(
            research_goal=f"Research on {intent_out.resolved_topic}",
            tasks=["Extract facts", "Analyze claims", "Synthesize findings"]
        )
        ev_out = EvidenceOutput(**state["evidence"])
        fc_out = FactCheckOutput(**state["fact_check"])
        analyst_out = AnalystOutput(**state["analysis"])
        
        report = await run_writer(planner_out, ev_out, analyst_out, fc_out)
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "report.md", "w") as f:
            f.write(report)
            
        emit_event(state, "writer", "complete", "Report generation complete")
        emit_event(state, "system", "complete", report, type_="report", fact_check_stats=fc_out.model_dump(), analysis_stats=analyst_out.model_dump(), evidence_stats=ev_out.model_dump(), claim_stats=ClaimVerificationOutput(**state["claims"]).model_dump())
        return {"report": report}
    except Exception as e:
        handle_node_error(e, "writer", state)

workflow = StateGraph(ResearchState)
workflow.add_node("intent_node", intent_node)
workflow.add_node("mapper_node", mapper_node)
workflow.add_node("search_node", search_node)
workflow.add_node("extractor_node", extractor_node)
workflow.add_node("fact_checker_node", fact_checker_node)
workflow.add_node("claim_extractor_node", claim_extractor_node)
workflow.add_node("claim_verifier_node", claim_verifier_node)
workflow.add_node("evidence_compressor_node", evidence_compressor_node)
workflow.add_node("analyst_node", analyst_node)
workflow.add_node("writer_node", writer_node)

workflow.add_edge(START, "intent_node")
workflow.add_edge("intent_node", "mapper_node")
workflow.add_edge("mapper_node", "search_node")
workflow.add_edge("search_node", "extractor_node")
workflow.add_edge("extractor_node", "fact_checker_node")
workflow.add_edge("fact_checker_node", "claim_extractor_node")
workflow.add_edge("claim_extractor_node", "claim_verifier_node")
workflow.add_edge("claim_verifier_node", "evidence_compressor_node")
workflow.add_edge("evidence_compressor_node", "analyst_node")
workflow.add_edge("analyst_node", "writer_node")
workflow.add_edge("writer_node", END)

app_graph = workflow.compile()
