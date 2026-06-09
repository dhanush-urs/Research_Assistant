from langchain_core.messages import HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from models.schemas import PlannerOutput, SearchOutput, AnalystOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.4
)

async def run_writer(planner: PlannerOutput, search: SearchOutput, analyst: AnalystOutput) -> str:
    sources_text = "\n".join([f"- [{s.title}]({s.url}): {s.summary}" for s in search.sources])
    insights_text = "\n".join([f"- {i}" for i in analyst.insights])
    themes_text = "\n".join([f"- {t}" for t in analyst.themes])
    players_text = "\n".join([f"- {p}" for p in analyst.key_players])
    
    prompt = f"""You are a senior research writer. Write a comprehensive, structured research report based on the provided research goal, sources, and analysis.
Your output must be a markdown string with the exact following sections:
## Executive Summary
## Key Findings
## Detailed Analysis
## Recommendations
## Sources

Research Goal: {planner.research_goal}

Themes:
{themes_text}

Key Players:
{players_text}

Insights:
{insights_text}

Sources to cite (include these in the Sources section):
{sources_text}
"""
    response = await llm.ainvoke([HumanMessage(content=prompt)])
    return response.content
