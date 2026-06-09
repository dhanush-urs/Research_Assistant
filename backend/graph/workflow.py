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
from models.schemas import PlannerOutput, SearchOutput, ExtractorOutput, AnalystOutput, SessionMetadata

class ResearchState(TypedDict):
    session_id: str
    query: str
    plan: dict
    sources: dict
    extraction: dict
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

async def planner_node(state: ResearchState) -> dict:
    emit_event(state, "planner", "running", "Creating research plan...")
    try:
        result = await run_planner(state["query"])
        plan_dict = result.model_dump()
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "research_plan.json", "w") as f:
            json.dump(plan_dict, f, indent=2)
            
        emit_event(state, "planner", "complete", f"Created {len(result.tasks)} research tasks")
        emit_event(state, "planner", "info", f"Generated {len(result.tasks)} research tasks", type_="log")
        return {"plan": plan_dict}
    except Exception as e:
        handle_node_error(e, "planner", state)

async def search_node(state: ResearchState) -> dict:
    emit_event(state, "search", "running", "Gathering sources...")
    try:
        planner_out = PlannerOutput(**state["plan"])
        emit_event(state, "search", "info", "Searching Tavily", type_="log")
        result = await run_search(planner_out)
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
        
        # Save to disk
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

async def analyst_node(state: ResearchState) -> dict:
    emit_event(state, "analyst", "running", "Analyzing sources...")
    emit_event(state, "analyst", "info", "Generating insights", type_="log")
    try:
        ext_out = ExtractorOutput(**state["extraction"])
        result = await run_analyst(ext_out)
        analysis_dict = result.model_dump()
        emit_event(state, "analyst", "complete", f"Extracted {len(result.insights)} insights and {len(result.themes)} themes")
        return {"analysis": analysis_dict}
    except Exception as e:
        handle_node_error(e, "analyst", state)

async def writer_node(state: ResearchState) -> dict:
    emit_event(state, "writer", "running", "Writing research report...")
    emit_event(state, "writer", "info", "Generating report", type_="log")
    try:
        planner_out = PlannerOutput(**state["plan"])
        ext_out = ExtractorOutput(**state["extraction"])
        analyst_out = AnalystOutput(**state["analysis"])
        report = await run_writer(planner_out, ext_out, analyst_out)
        
        run_dir = Path("data/research_runs") / state["session_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / "report.md", "w") as f:
            f.write(report)
            
        emit_event(state, "writer", "complete", "Report generation complete")
        emit_event(state, "system", "complete", report, type_="report")
        return {"report": report}
    except Exception as e:
        handle_node_error(e, "writer", state)

workflow = StateGraph(ResearchState)
workflow.add_node("planner_node", planner_node)
workflow.add_node("search_node", search_node)
workflow.add_node("extractor_node", extractor_node)
workflow.add_node("analyst_node", analyst_node)
workflow.add_node("writer_node", writer_node)

workflow.add_edge(START, "planner_node")
workflow.add_edge("planner_node", "search_node")
workflow.add_edge("search_node", "extractor_node")
workflow.add_edge("extractor_node", "analyst_node")
workflow.add_edge("analyst_node", "writer_node")
workflow.add_edge("writer_node", END)

app_graph = workflow.compile()
