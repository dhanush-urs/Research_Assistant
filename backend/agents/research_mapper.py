from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from models.schemas import MapperOutput, IntentOutput
from config import settings
from typing import Callable

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.3
)

async def run_mapper(intent: IntentOutput, emit_cb: Callable) -> MapperOutput:
    emit_cb("info", f"Mapping research directions for: {intent.resolved_topic}", "log")
    
    scale_map = {
        "small": 10,
        "medium": 25,
        "large": 50
    }
    num_subtopics = scale_map.get(intent.scale, 25)
    
    prompt = f"""You are a senior research planner. Your task is to decompose a broad topic into EXACTLY {num_subtopics} major subtopics for deep research.
Remove overlap, rank them by importance, and ensure they cover fundamental concepts, recent trends, applications, and challenges.

Resolved Topic: {intent.resolved_topic}
Domain: {intent.domain}
"""
    structured_llm = llm.with_structured_output(MapperOutput)
    try:
        result = await structured_llm.ainvoke([HumanMessage(content=prompt)])
        emit_cb("info", f"Decomposed into {len(result.subtopics)} subtopics", "log")
        return result
    except Exception as e:
        emit_cb("error", f"Mapper failed, using procedural fallback: {e}", "log")
        return MapperOutput(
            topic=intent.resolved_topic,
            subtopics=[f"{intent.resolved_topic} aspect {i}" for i in range(1, num_subtopics + 1)]
        )
