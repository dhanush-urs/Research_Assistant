from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import PlannerOutput
from config import settings
from utils.parser import safe_parse_json
from utils.retries import with_retries

llm = get_llm(settings.planner_model, temperature=0.3)

async def run_planner(query: str) -> PlannerOutput:
    prompt = f"""You are a senior research planner. Given a user query, break it down into a concrete research goal and exactly 5 actionable research tasks.
User Query: {query}

Output valid JSON ONLY matching this schema:
{{
  "research_goal": "string",
  "tasks": ["string", "string"]
}}
"""
    async def fetch_plan():
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content

    content = await with_retries(fetch_plan, max_retries=3, base_delay=1)
    data = safe_parse_json(content)
    return PlannerOutput(**data)
