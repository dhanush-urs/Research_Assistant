from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import PlannerOutput
from config import settings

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
    response = await llm.ainvoke([HumanMessage(content=prompt)])
    content = response.content.replace("```json", "").replace("```", "").strip()
    import json
    data = json.loads(content)
    return PlannerOutput(**data)
