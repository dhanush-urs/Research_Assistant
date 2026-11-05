import asyncio
from graph.state import app_graph
from models.schemas import ResearchRequest
from langchain_core.runnables import RunnableConfig

async def main():
    state = {"query": "The path to fully autonomous cybersecurity operations centers (SOCs)"}
    config = RunnableConfig(configurable={"thread_id": "test_bug_hunt"})
    
    async for event in app_graph.astream(state, config=config):
        for node, node_state in event.items():
            print(f"Node completed: {node}")
            if "events" in node_state:
                for e in node_state["events"]:
                    if "RAW_LLM" in e.get("message", "") or "Failed to extract" in e.get("message", "") or "Timeout" in e.get("message", "") or "CLAIMS" in e.get("message", ""):
                        print(e["message"])

if __name__ == "__main__":
    asyncio.run(main())
