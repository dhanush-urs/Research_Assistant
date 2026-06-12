import asyncio
from backend.models.schemas import EvidenceOutput, FactCheckOutput, ClaimVerificationOutput, Finding
from pathlib import Path
import json

async def main():
    session_id = "test_session_analyst"
    run_dir = Path("data/research_runs") / session_id
    run_dir.mkdir(parents=True, exist_ok=True)
    
    state = {
        "session_id": session_id,
        "query": "quantum computing",
        "evidence": {"documents": [], "words_compressed": 0, "original_words": 0, "compression_ratio": 0},
        "fact_check": {"documents": [], "conflicts": [], "duplicates_removed": 0, "average_quality_score": 90},
        "claims": {"verified_claims": [], "conflicts": [], "total_rejected": 0},
        "progress": [],
        "logs": [],
        "event_queue": asyncio.Queue()
    }
    
    from backend.graph.workflow import analyst_node
    try:
        res = await analyst_node(state)
        print("Result:", json.dumps(res, indent=2))
        
        while not state["event_queue"].empty():
            ev = await state["event_queue"].get()
            print("Event:", ev)
            
    except Exception as e:
        print("Error:", e)

if __name__ == "__main__":
    asyncio.run(main())
