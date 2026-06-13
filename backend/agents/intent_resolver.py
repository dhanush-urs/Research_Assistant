from llm import get_llm
from langchain_core.messages import HumanMessage
from models.schemas import IntentOutput
from config import settings
from typing import Callable
from utils.parser import safe_parse_json
from utils.retries import with_retries

llm = get_llm(settings.intent_model, temperature=0.0)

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
   - "research": Extremely broad, covering entire disciplines.

Output valid JSON ONLY matching this schema:
{{
  "user_query": "{query}",
  "resolved_topic": "string",
  "domain": "string",
  "aliases": ["string"],
  "scale": "small" | "medium" | "large" | "research"
}}

Query: {query}
"""
    # OpenRouter's structured output compatibility varies, using JSON mode or raw output with parsing
    async def fetch_intent():
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content
        
    content = await with_retries(fetch_intent, max_retries=3, base_delay=1)
    data = safe_parse_json(content)
    
    # Ensure 'user_query' is in the returned model (needs to be added to Schema too)
    data['user_query'] = query
    result = IntentOutput(**data)
    
    emit_cb("info", f"Resolved Topic: {result.resolved_topic} (Scale: {result.scale})", "log")
    return result
