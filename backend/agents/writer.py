from langchain_core.messages import HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from models.schemas import PlannerOutput, ExtractorOutput, AnalystOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.4
)

async def run_writer(planner: PlannerOutput, extractor: ExtractorOutput, analyst: AnalystOutput) -> str:
    sources_text = "\n".join([f"- [{doc.title}]({doc.url}) — {doc.publication_date} — {doc.source_type}" for doc in extractor.documents if doc.extraction_status == "success"])
    insights_text = "\n".join([f"- {i}" for i in analyst.insights])
    themes_text = "\n".join([f"- {t}" for t in analyst.themes])
    observations_text = "\n".join([f"- {o}" for o in analyst.observations])
    
    prompt = f"""You are a research report writer. You have access to extracted content from real webpages and a structured analysis. Write a comprehensive research report.
Rules:
- Every major claim must cite a source using format: (Source: Title)
- Use only information present in the extracted content or analysis
- Do not invent statistics or facts
- Be specific — use exact numbers and quotes from the content when available

Your report must contain these exact sections:
## Executive Summary
## Key Findings
## Analysis
## Recommendations
## Sources

Research Goal: {planner.research_goal}

Themes:
{themes_text}

Observations:
{observations_text}

Insights:
{insights_text}

Sources to cite (include these in the Sources section):
{sources_text}
"""
    response = await llm.ainvoke([HumanMessage(content=prompt)])
    return response.content
