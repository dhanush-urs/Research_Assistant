import asyncio
import sys
import uuid
import time
from graph.workflow_plugin import run_workflow

async def main():
    query = sys.argv[1] if len(sys.argv) > 1 else "Future of RAG vs Long Context Models"
    run_id = str(uuid.uuid4())
    print("==================================================")
    print(f"STARTING E2E VALIDATION: {query}")
    print(f"RUN ID: {run_id}")
    print("==================================================")

    start_time = time.time()
    
    # We will use run_workflow which returns the final state
    final_state = await run_workflow(run_id, query, None)
    
    end_time = time.time()
    runtime = end_time - start_time
    
    print("\n==================================================")
    print("E2E RESULTS CAPTURE")
    print("==================================================")
    
    sources = final_state.get("sources", {}).get("sources", [])
    extracted_docs = final_state.get("extraction", {}).get("documents", [])
    passed_docs = [d for d in extracted_docs if getattr(d, 'status', None) == "passed"]
    rejected_docs = [d for d in extracted_docs if getattr(d, 'status', None) == "rejected"]
    
    fc_out = final_state.get("fact_check", {})
    claims_out = final_state.get("extracted_claims", {}).get("claims", [])
    verified_claims = final_state.get("claims", {}).get("verified_claims", [])
    
    ev_graph = final_state.get("evidence_graph", {})
    ev_nodes = ev_graph.get("source_nodes", []) + ev_graph.get("claim_nodes", [])
    ev_edges = ev_graph.get("edges", [])
    
    findings = final_state.get("analysis", {}).get("consensus_findings", [])
    report = final_state.get("report", "")
    citations = report.count("[") if report else 0 # Rough estimate of citations
    
    print(f"Total Runtime: {runtime:.2f}s")
    print(f"Source count: {len(sources)}")
    print(f"Extracted document count: {len(extracted_docs)}")
    print(f"Passed document count: {len(passed_docs)}")
    print(f"Rejected document count: {len(rejected_docs)}")
    print(f"Claim count: {len(claims_out)}")
    print(f"Verified claim count: {len(verified_claims)}")
    print(f"Evidence graph node count: {len(ev_nodes)}")
    print(f"Evidence graph edge count: {len(ev_edges)}")
    print(f"Findings count: {len(findings)}")
    print(f"Final report length: {len(report)} characters")
    print(f"Citation count (rough): {citations}")
    
    print("\n==================================================")
    print("REPORT PREVIEW")
    print("==================================================")
    if report:
        print(report[:1000] + "...\n[TRUNCATED]")
    else:
        print("NO REPORT GENERATED.")

if __name__ == "__main__":
    asyncio.run(main())
