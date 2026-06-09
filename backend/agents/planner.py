from langchain_google_genai import ChatGoogleGenerativeAI
from models.schemas import PlannerOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.2
)

async def run_planner(query: str) -> PlannerOutput:
    prompt = f"""You are a senior research planner. Given a user query, break it down into a concrete research goal and exactly 5 actionable research tasks.
User Query: {query}
"""
    structured_llm = llm.with_structured_output(PlannerOutput)
    result = await structured_llm.ainvoke(prompt)
    return result
