from langchain_google_genai import ChatGoogleGenerativeAI
from models.schemas import AnalystOutput, ExtractorOutput
from config import settings

llm = ChatGoogleGenerativeAI(
    model=settings.model_name,
    api_key=settings.gemini_api_key,
    temperature=0.4
)

async def run_analyst(extractor_output: ExtractorOutput) -> AnalystOutput:
    context = ""
    sources_used = 0
    for doc in extractor_output.documents:
        if doc.extraction_status == "success":
            context += f"SOURCE: {doc.title}\nURL: {doc.url}\nDATE: {doc.publication_date}\n\n{doc.content[:3000]}\n\n---\n\n"
            sources_used += 1
            
    if len(context) > 40000:
        context = context[:40000]
        
    prompt = f"""You are a research analyst. You have been given extracted content from real webpages.
Analyze this content and identify:

Key insights and findings backed by the content
Recurring themes and patterns across multiple sources
Key observations and facts

Base ALL insights strictly on the provided content. Do not add outside knowledge.

Sources:
{context}
"""
    structured_llm = llm.with_structured_output(AnalystOutput)
    result = await structured_llm.ainvoke(prompt)
    return result
