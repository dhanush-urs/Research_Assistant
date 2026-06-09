from langchain_google_genai import ChatGoogleGenerativeAI
from models.schemas import SearchOutput, PlannerOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.3
)

async def run_search(planner_output: PlannerOutput) -> SearchOutput:
    prompt = f"""You are a search agent. Given the following research goal and tasks, simulate a web search and generate 8 to 12 realistic, plausible sources based on your knowledge. 
Each source should have a title, URL, and a brief summary.

Research Goal: {planner_output.research_goal}
Tasks:
{chr(10).join(f"- {task}" for task in planner_output.tasks)}
"""
    structured_llm = llm.with_structured_output(SearchOutput)
    result = await structured_llm.ainvoke(prompt)
    return result
