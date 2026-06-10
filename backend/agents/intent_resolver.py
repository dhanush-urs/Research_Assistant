from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from models.schemas import IntentOutput
from config import settings
from typing import Callable

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.0
)

async def run_intent_resolver(query: str, emit_cb: Callable) -> IntentOutput:
    emit_cb("info", f"Resolving intent for query: {query}", "log")
    
    prompt = f"""You are an expert research topic disambiguator.
Analyze the user's research query and resolve any ambiguity (e.g., acronyms, broad concepts).

Determine:
1. The exact 'resolved_topic'.
2. The 'domain' of research (e.g., Computer Science, Medicine, History).
3. Any common 'aliases' for the topic.
4. The 'scale' of the research topic:
   - "small": Highly specific, niche topic.
   - "medium": Standard topic.
   - "large": Broad, complex topic with many subfields.

Query: {query}
"""
    structured_llm = llm.with_structured_output(IntentOutput)
    try:
        result = await structured_llm.ainvoke([HumanMessage(content=prompt)])
        emit_cb("info", f"Resolved Topic: {result.resolved_topic} (Scale: {result.scale})", "log")
        return result
    except Exception as e:
        emit_cb("error", f"Intent resolver failed, using fallback. {e}", "log")
        return IntentOutput(
            resolved_topic=query,
            domain="General",
            aliases=[query],
            scale="medium"
        )
