from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import MapperOutput, IntentOutput
from config import settings
from typing import Callable

llm = get_llm(settings.planner_model, temperature=0.3)

async def run_mapper(intent: IntentOutput, emit_cb: Callable) -> MapperOutput:
    emit_cb("info", f"Mapping research directions for: {intent.resolved_topic}", "log")
    
    scale_map = {
        "small": 15,     # ~75 sources
        "medium": 35,    # ~175 sources
        "large": 75,     # ~375 sources
        "research": 150  # ~750 sources
    }
    num_subtopics = scale_map.get(intent.scale, 35)
    
    prompt = f"""You are a senior research planner. Your task is to decompose a broad topic into EXACTLY {num_subtopics} major subtopics for deep research.
Remove overlap, rank them by importance, and ensure they cover fundamental concepts, recent trends, applications, and challenges.

Resolved Topic: {intent.resolved_topic}
Output valid JSON ONLY matching this schema:
{{
  "topic": "string",
  "subtopics": ["string", "string"]
}}
"""
    response = await llm.ainvoke([HumanMessage(content=prompt)])
    content = response.content.replace("```json", "").replace("```", "").strip()
    import json
    data = json.loads(content)
    result = MapperOutput(**data)
    emit_cb("info", f"Decomposed into {len(result.subtopics)} subtopics", "log")
    return result
