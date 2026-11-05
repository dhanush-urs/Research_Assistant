from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import MapperOutput, IntentOutput
from config import settings
from typing import Callable
from utils.parser import safe_parse_json
from utils.retries import with_retries

llm = get_llm("PLANNER", temperature=0.3)

async def run_mapper(intent: IntentOutput, emit_cb: Callable) -> MapperOutput:
    emit_cb("info", f"Mapping research directions for: {intent.resolved_topic}", "log")
    
    scale_map = {
        "small": 8,      # 5-10
        "medium": 12,    # 10-15
        "large": 20,     # 20-30 max
        "research": 30   # 20-30 max
    }
    num_subtopics = scale_map.get(intent.scale, 12)
    
    prompt = f"""You are a senior research planner. Your task is to decompose a broad topic into UP TO {num_subtopics} major subtopics for deep research.
NEVER exceed 30 subtopics. Prioritize depth and relevance over quantity.
CRITICAL: Discard any subtopic that is not directly and exclusively tied to the core topic. Do not generate filler subtopics just to reach the count.
Remove overlap, rank them by importance, and ensure they cover fundamental concepts, recent trends, applications, and challenges of the core topic.

Resolved Topic: {intent.resolved_topic}
Output valid JSON ONLY matching this schema:
{{
  "topic": "string",
  "subtopics": ["string", "string"]
}}
"""
    async def fetch_mapper():
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content
        
    content = await with_retries(fetch_mapper, max_retries=3, base_delay=1)
    data = safe_parse_json(content)
    result = MapperOutput(**data)
    emit_cb("info", f"Decomposed into {len(result.subtopics)} subtopics", "log")
    return result
