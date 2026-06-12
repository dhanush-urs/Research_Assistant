import asyncio
from backend.config import settings
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage

async def check_model(model_id):
    llm = ChatOpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key=settings.openrouter_api_key,
        model=model_id,
        max_retries=0
    )
    try:
        res = await asyncio.wait_for(llm.ainvoke([HumanMessage(content="Hello")]), timeout=10)
        print(f"SUCCESS: {model_id} -> {res.content}")
        return True
    except Exception as e:
        print(f"FAILED: {model_id} -> {type(e).__name__}: {e}")
        return False

async def main():
    models = [
        "google/gemini-2.0-flash-exp:free",
        "mistralai/mistral-7b-instruct:free",
        "qwen/qwen-2.5-72b-instruct:free",
        "nvidia/llama-3.1-nemotron-70b-instruct:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "openchat/openchat-7b:free",
        "gryphe/mythomax-l2-13b:free",
        "deepseek/deepseek-chat:free"
    ]
    tasks = [check_model(m) for m in models]
    await asyncio.gather(*tasks)

asyncio.run(main())
