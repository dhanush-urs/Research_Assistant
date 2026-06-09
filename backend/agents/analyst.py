from langchain_google_genai import ChatGoogleGenerativeAI
from models.schemas import AnalystOutput, SearchOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.4
)

async def run_analyst(search_output: SearchOutput) -> AnalystOutput:
    sources_text = "\n".join([f"Title: {s.title}\nURL: {s.url}\nSummary: {s.summary}\n" for s in search_output.sources])
    prompt = f"""You are a research analyst. Based on the following sources, analyze patterns, trends, and insights. 
Extract key insights, overarching themes, and any key players (entities/organizations/people) mentioned.

Sources:
{sources_text}
"""
    structured_llm = llm.with_structured_output(AnalystOutput)
    result = await structured_llm.ainvoke(prompt)
    return result
