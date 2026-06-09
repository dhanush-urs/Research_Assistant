from typing import TypedDict, List, Dict, Any
from langgraph.graph import StateGraph, START, END
import asyncio
from datetime import datetime
from agents.planner import run_planner
from agents.search import run_search
from agents.analyst import run_analyst
from agents.writer import run_writer
from models.schemas import PlannerOutput, SearchOutput, AnalystOutput

class ResearchState(TypedDict):
    query: str
    plan: dict
    sources: dict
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

def emit_event(state: ResearchState, agent: str, status: str, message: str, type_: str = "progress"):
    event = {
        "type": type_,
        "agent": agent,
        "status": status,
        "message": message,
        "timestamp": datetime.utcnow().isoformat()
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
        emit_event(state, "planner", "complete", f"Created {len(result.tasks)} research tasks")
        return {"plan": plan_dict}
    except Exception as e:
        handle_node_error(e, "planner", state)

async def search_node(state: ResearchState) -> dict:
    emit_event(state, "search", "running", "Gathering sources...")
    try:
        planner_out = PlannerOutput(**state["plan"])
        result = await run_search(planner_out)
        sources_dict = result.model_dump()
        emit_event(state, "search", "complete", f"Found {len(result.sources)} sources")
        return {"sources": sources_dict}
    except Exception as e:
        handle_node_error(e, "search", state)

async def analyst_node(state: ResearchState) -> dict:
    emit_event(state, "analyst", "running", "Analyzing sources...")
    try:
        search_out = SearchOutput(**state["sources"])
        result = await run_analyst(search_out)
        analysis_dict = result.model_dump()
        emit_event(state, "analyst", "complete", f"Extracted {len(result.insights)} insights and {len(result.themes)} themes")
        return {"analysis": analysis_dict}
    except Exception as e:
        handle_node_error(e, "analyst", state)

async def writer_node(state: ResearchState) -> dict:
    emit_event(state, "writer", "running", "Writing research report...")
    try:
        planner_out = PlannerOutput(**state["plan"])
        search_out = SearchOutput(**state["sources"])
        analyst_out = AnalystOutput(**state["analysis"])
        report = await run_writer(planner_out, search_out, analyst_out)
        emit_event(state, "writer", "complete", "Report generation complete")
        emit_event(state, "system", "complete", report, type_="report")
        return {"report": report}
    except Exception as e:
        handle_node_error(e, "writer", state)

workflow = StateGraph(ResearchState)
workflow.add_node("planner_node", planner_node)
workflow.add_node("search_node", search_node)
workflow.add_node("analyst_node", analyst_node)
workflow.add_node("writer_node", writer_node)

workflow.add_edge(START, "planner_node")
workflow.add_edge("planner_node", "search_node")
workflow.add_edge("search_node", "analyst_node")
workflow.add_edge("analyst_node", "writer_node")
workflow.add_edge("writer_node", END)

app_graph = workflow.compile()
