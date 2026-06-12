import asyncio
from backend.llm import get_llm
from langchain_core.messages import HumanMessage

async def main():
    llm = get_llm("meta-llama/llama-3.3-70b-instruct:free")
    # override max_retries for testing
    llm.max_retries = 0
    for f in llm.fallbacks:
        f.max_retries = 0
    try:
        res = await llm.ainvoke([HumanMessage(content="Hello")])
        print("Success:", res.content)
    except Exception as e:
        print("Error:", e)

asyncio.run(main())
