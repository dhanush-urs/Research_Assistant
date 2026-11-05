import json
from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import PlannerOutput
from config import settings
from utils.parser import safe_parse_json
from utils.retries import with_retries

llm = get_llm("PLANNER", temperature=0.3)

async def run_planner(query: str) -> PlannerOutput:
    # Attempt 1: Normal generation (try structured output first if supported)
    prompt_normal = f"""You are a senior research planner. Given a user query, break it down into a concrete research goal and exactly 5 actionable research tasks.
Determine if the user query asks to compare two or more technologies, concepts, or entities (e.g., 'RAG vs Long Context', 'React vs Vue'). If so, set is_comparison_query to true.
User Query: {query}

Output valid JSON ONLY matching this schema:
{{
  "research_goal": "string",
  "tasks": ["string", "string", "string", "string", "string"],
  "is_comparison_query": boolean
}}"""

    # Attempt 2: Strict JSON instruction
    prompt_strict = f"""You are a senior research planner. Given a user query, break it down into a concrete research goal and exactly 5 actionable research tasks.
Determine if the user query asks to compare two or more technologies, concepts, or entities. If so, set is_comparison_query to true.
User Query: {query}

CRITICAL: Return ONLY raw, valid JSON. No markdown, no explanations, no trailing commas.
{{
  "research_goal": "string",
  "tasks": ["string", "string", "string", "string", "string"],
  "is_comparison_query": boolean
}}"""

    # Attempt 3: Compact schema
    prompt_compact = f"""Plan research for: {query}
Determine if it is a comparison query. Return ONLY valid JSON:
{{"research_goal":"...","tasks":["...","...","...","...","..."],"is_comparison_query":true}}"""

    prompts = [prompt_normal, prompt_strict, prompt_compact]
    
    # Try structured output first if the provider supports it
    structured_llm = None
    try:
        if hasattr(llm, "with_structured_output"):
            structured_llm = llm.with_structured_output(PlannerOutput)
    except Exception:
        pass

    for attempt, prompt_text in enumerate(prompts, 1):
        try:
            if structured_llm and attempt == 1:
                # Try structured output on first attempt
                res = await structured_llm.ainvoke([HumanMessage(content=prompt_text)])
                if isinstance(res, PlannerOutput):
                    return res
                # if it returned a dict instead
                if isinstance(res, dict):
                    return PlannerOutput(**res)
        except Exception:
            pass # Fall back to string parsing
            
        try:
            async def fetch_plan():
                response = await llm.ainvoke([HumanMessage(content=prompt_text)])
                return response.content

            content = await with_retries(fetch_plan, max_retries=1, base_delay=1)
            data = safe_parse_json(content)
            return PlannerOutput(**data)
        except Exception as e:
            if attempt == 3:
                print(f"Planner failed after 3 attempts: {e}")
            continue

    # Fallback if all attempts fail
    return PlannerOutput(
        research_goal=query,
        tasks=[
            "Research topic",
            "Collect sources",
            "Extract evidence",
            "Generate report"
        ]
    )
