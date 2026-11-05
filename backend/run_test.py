import asyncio
from graph.workflow_plugin import run_workflow
import uuid

import sys

async def main():
    run_id = str(uuid.uuid4())
    query = sys.argv[1] if len(sys.argv) > 1 else "Future of RAG vs Long Context Models"
    print(f"Running query '{query}'... {run_id}")
    
    final_state = await run_workflow(run_id, query, None)
    
    print(f"Done! Run ID: {run_id}")
    print(f"Report generated: {final_state.get('report', 'No report generated')}")

if __name__ == "__main__":
    asyncio.run(main())
