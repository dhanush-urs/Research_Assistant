import asyncio
from backend.llm import get_llm
from langchain_core.messages import HumanMessage

async def main():
    print("Starting LLM call...")
    llm = get_llm("meta-llama/llama-3.3-70b-instruct:free")
    try:
        res = await asyncio.wait_for(llm.ainvoke([HumanMessage(content="Hello")]), timeout=20)
        print("Response:", res.content)
    except Exception as e:
        print("Error:", e)

asyncio.run(main())
