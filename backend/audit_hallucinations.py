import json
import os
import re

runs_dir = "data/research_runs"
try:
    latest_run = max([os.path.join(runs_dir, d) for d in os.listdir(runs_dir) if os.path.isdir(os.path.join(runs_dir, d))], key=os.path.getmtime)
except ValueError:
    print("No research runs found.")
    exit(1)

print(f"Auditing run: {latest_run}")

# Load evidence
with open(f"{latest_run}/evidence_graph.json", "r") as f:
    graph = json.load(f)

claims = graph.get("claim_nodes", [])
topics = graph.get("topic_nodes", [])

# Collect all text
evidence_texts = [c.get("text", "") for c in claims] + [c.get("subject", "") for c in claims] + [t.get("name", "") for t in topics]
full_evidence = " ".join(evidence_texts).lower()

flagged_entities = [
    "Retrieval-Augmented Generation (RAG)",
    "Long-Context LLMs",
    "GLUE",
    "SuperGLUE",
    "MMLU",
    "finance",
    "healthcare"
]

results = []
for entity in flagged_entities:
    # Check if entity or common aliases exist in evidence
    aliases = [entity.lower()]
    if "(RAG)" in entity:
        aliases.extend(["rag", "retrieval augmented generation"])
    if "LLMs" in entity:
        aliases.append(entity.replace("LLMs", "llm").lower())
        
    found = any(a in full_evidence for a in aliases)
    
    match_texts = []
    if found:
        for t in evidence_texts:
            if any(a in t.lower() for a in aliases):
                match_texts.append(t)
                
    results.append({
        "entity": entity,
        "evidence_matches_found": len(match_texts),
        "evidence_documents": match_texts[:2],
        "validation_reason": "Entity found through alias/synonym but strict validator missed it" if found else "Writer introduced unsupported concept extrapolated from domain knowledge"
    })

print(json.dumps(results, indent=2))
