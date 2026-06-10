from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from models.schemas import PlannerOutput, EvidenceOutput, AnalystOutput, FactCheckOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.3
)

async def run_writer(planner: PlannerOutput, evidence: EvidenceOutput, analyst: AnalystOutput, fact_check: FactCheckOutput) -> str:
    valid_docs = evidence.documents
    sources_text = "\n".join([f"- [{doc.title}]({doc.url}) — (Category: {getattr(doc, 'category', 'Unknown')}, Score: {doc.quality_score})" for doc in valid_docs])
    
    def format_finding(f):
        supports = "\n".join([f"  - {s}" for s in f.supporting_sources]) if f.supporting_sources else "  - None"
        contradicts = "\n".join([f"  - {s}" for s in f.contradicting_sources]) if f.contradicting_sources else "  - None"
        claims = "\n".join([f"  - #{cid}" for cid in f.verified_claim_ids]) if f.verified_claim_ids else "  - None"
        return f"Finding:\n{f.finding}\n\nConfidence:\n{f.confidence}%\n\nSupporting Claims:\n{claims}\n\nSupporting Sources:\n{supports}\n\nContradictions:\n{contradicts}\n"
    
    consensus_text = "\n---\n".join([format_finding(f) for f in analyst.consensus_findings])
    conflicts_text = "\n---\n".join([format_finding(f) for f in analyst.conflicting_findings])
    
    trends_text = "\n".join([f"- {t}" for t in analyst.emerging_trends])
    gaps_text = "\n".join([f"- {o}" for o in analyst.research_gaps])
    insights_text = "\n".join([f"- {i}" for i in analyst.unique_insights])
    
    prompt = f"""You are a research report writer. Write a comprehensive research report using ONLY the structured evidence provided below.
Rules:
- Do not invent statistics or facts.
- Do not summarize documents; write a synthesized report.
- Every finding in the "Consensus Findings" and "Conflicting Findings" sections must be formatted exactly as:
Finding:
[Text]

Confidence:
[Score]%

Supporting Claims:
[IDs]

Supporting Sources:
[Sources]

Contradictions:
[Sources]

Your report must contain these exact sections:
## Executive Summary
## Emerging Trends
## Unique Insights
## Research Gaps
## Consensus Findings
## Conflicting Findings
## Sources

Research Goal: {planner.research_goal}

Overall Average Confidence: {analyst.average_confidence:.1f}%
Average Source Quality: {fact_check.average_quality_score:.1f}/100

Emerging Trends:
{trends_text if trends_text else "None"}

Unique Insights:
{insights_text if insights_text else "None"}

Research Gaps:
{gaps_text if gaps_text else "None"}

Consensus Findings:
{consensus_text if consensus_text else "None"}

Conflicting Findings:
{conflicts_text if conflicts_text else "None detected"}

Sources to cite (include these in the Sources section):
{sources_text}
"""
    if len(prompt.split()) > settings.max_writer_words:
        prompt = " ".join(prompt.split()[:settings.max_writer_words])
        
    try:
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content
    except Exception as e:
        err = str(e).lower()
        if "429" in err or "quota" in err or "exhausted" in err:
            return f"""# Research Report: {planner.research_goal}\n\n## Research Confidence Summary\nOverall Average Confidence: {analyst.average_confidence:.1f}%\n\n## Source Quality Overview\nAverage Source Quality: {fact_check.average_quality_score:.1f}/100\n\n## Evidence Summary\n*Note: The narrative report generation was interrupted due to API quota exhaustion. Below is the structured evidence.*\n\n### Consensus Findings\n{consensus_text}\n\n### Conflicting Findings\n{conflicts_text}\n\n## Sources\n{sources_text}"""
        raise e
