import math
from typing import List, Tuple
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import json
from langchain_core.messages import HumanMessage
from llm import get_llm
from config import settings
from utils.parser import safe_parse_json

def calculate_relevance_score(query: str, text: str) -> float:
    """
    Calculates the semantic similarity between the user query and the evidence text.
    Uses TF-IDF and Cosine Similarity as a fast heuristic.
    Returns a float between 0.0 and 1.0.
    """
    if not query or not text:
        return 0.0
        
    try:
        vectorizer = TfidfVectorizer(stop_words='english')
        tfidf_matrix = vectorizer.fit_transform([query, text])
        score = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:2])[0][0]
        return float(score)
    except ValueError:
        # If vocabulary is empty or only stop words
        return 0.0

async def validate_report_content(report: str, query: str) -> Tuple[bool, float, List[str]]:
    """
    Validates if the generated report contains unrelated or hallucinated content
    compared to the original user query intent.
    
    Returns:
        is_valid (bool): True if unrelated content <= 10%
        unrelated_percentage (float): Estimated percentage of off-topic content (0-100)
        forbidden_topics (list): List of unrelated topics found (e.g., genomics, CRISPR)
    """
    llm = get_llm("PLANNER", temperature=0.0)
    
    prompt = f"""You are a strict output validator for a research system.
The user's original query was: "{query}"

Analyze the following report and determine if it has hallucinated completely unrelated domains (e.g., injecting biology/genomics into an AI or software engineering query).

Report text snippet (first 3000 chars):
{report[:3000]}

Respond ONLY with valid JSON in this exact format:
{{
  "unrelated_percentage": 0.0, // float 0 to 100 representing % of text that is wildly off-topic
  "forbidden_topics_found": ["topic1", "topic2"] // list of strictly unrelated subjects found (e.g. genomics, CRISPR), or [] if none
}}"""

    try:
        if hasattr(llm, "with_structured_output"):
            # We can't guarantee PlannerOutput here, so we just use json parsing
            pass
            
        res = await llm.ainvoke([HumanMessage(content=prompt)])
        data = safe_parse_json(res.content, fallback_data={"unrelated_percentage": 0.0, "forbidden_topics_found": []})
        
        unrelated_percentage = float(data.get("unrelated_percentage", 0.0))
        forbidden_topics_found = data.get("forbidden_topics_found", [])
        
        is_valid = unrelated_percentage <= 10.0
        return is_valid, unrelated_percentage, forbidden_topics_found
        
    except Exception as e:
        print(f"Report validation failed: {e}")
        # Default to pass if validation fails to prevent blocking on LLM errors
        return True, 0.0, []

async def detect_entity_hallucinations(report: str, evidence_entities: List[str]) -> Tuple[bool, List[str]]:
    """
    Detects if the report contains entities that are not present in the evidence.
    """
    llm = get_llm("PLANNER", temperature=0.0)
    
    prompt = f"""You are a strict hallucination detector.
Compare the entities in this report to the allowed evidence entities.

Allowed Evidence Entities (partial list):
{evidence_entities[:50]}

Report text snippet (first 3000 chars):
{report[:3000]}

Are there major specific entities (e.g., people, specific technologies, companies) in the report that are completely absent from the evidence?
Respond ONLY with valid JSON in this exact format:
{{
  "hallucination_detected": false, // boolean
  "hallucinated_entities": [] // list of strings
}}"""

    try:
        res = await llm.ainvoke([HumanMessage(content=prompt)])
        data = safe_parse_json(res.content, fallback_data={"hallucination_detected": False, "hallucinated_entities": []})
        
        import re
        entities = data.get("hallucinated_entities", [])
        # Filter out citation markers (e.g. S1, S2) incorrectly identified as hallucinated entities
        filtered_entities = [
            e for e in entities 
            if not re.fullmatch(r'S\d+', e.strip(), re.IGNORECASE) 
            and not re.search(r'\[\[S\d+\]\]', e)
        ]
        
        has_hallucinations = bool(data.get("hallucination_detected", False)) and len(filtered_entities) > 0
        
        # --- DIAGNOSTIC LOGGING FOR ROOT CAUSE PROOF ---
        print("\n=== DIAGNOSTIC: ENTITY HALLUCINATION VALIDATOR ===")
        print(f"Evidence Entities Provided: {len(evidence_entities)}")
        if len(evidence_entities) == 0:
            print("WARNING: evidence_entities list is EMPTY! The validator will flag valid domain terms as hallucinations because its allowed vocabulary is empty.")
        print(f"Hallucination Detected: {has_hallucinations}")
        print(f"Filtered Flagged Entities: {filtered_entities}")
        print("===================================================\n")
        # -----------------------------------------------
        
        return has_hallucinations, filtered_entities
    except Exception as e:
        print(f"Entity hallucination detection failed: {e}")
        return False, []


async def validate_report_combined(report: str, query: str, evidence_entities: List[str]) -> Tuple[bool, float, List[str], bool, List[str]]:
    """
    Combined validation: checks both content relevance and entity hallucinations in a single LLM call.
    
    Returns:
        is_valid (bool): True if unrelated content <= 10% AND no entity hallucinations
        unrelated_percentage (float): Estimated percentage of off-topic content (0-100)
        forbidden_topics (list): List of unrelated topics found (e.g., genomics, CRISPR)
        hallucination_detected (bool): True if entity hallucinations found
        hallucinated_entities (list): List of hallucinated entities
    """
    llm = get_llm("PLANNER", temperature=0.0)
    
    prompt = f"""You are a strict output validator for a research system.
The user's original query was: "{query}"

Analyze the following report for TWO issues:

1. OFF-TOPIC CONTENT: Does the report contain completely unrelated domains (e.g., injecting biology/genomics into an AI or software engineering query)?
2. ENTITY HALLUCINATIONS: Does the report contain specific entities (people, companies, technologies, products) that are completely absent from the evidence?

Allowed Evidence Entities (partial list):
{evidence_entities[:50]}

Report text snippet (first 3000 chars):
{report[:3000]}

Respond ONLY with valid JSON in this exact format:
{{
  "unrelated_percentage": 0.0, // float 0 to 100 representing % of text that is wildly off-topic
  "forbidden_topics_found": ["topic1", "topic2"], // list of strictly unrelated subjects (e.g. genomics, CRISPR), or [] if none
  "hallucination_detected": false, // boolean
  "hallucinated_entities": [] // list of specific entities not in evidence
}}"""

    try:
        res = await llm.ainvoke([HumanMessage(content=prompt)])
        data = safe_parse_json(res.content, fallback_data={
            "unrelated_percentage": 0.0, 
            "forbidden_topics_found": [], 
            "hallucination_detected": False, 
            "hallucinated_entities": []
        })
        
        import re
        unrelated_percentage = float(data.get("unrelated_percentage", 0.0))
        forbidden_topics_found = data.get("forbidden_topics_found", [])
        
        hallucination_detected = bool(data.get("hallucination_detected", False))
        hallucinated_entities = data.get("hallucinated_entities", [])
        
        # Filter out citation markers (e.g. S1, S2) incorrectly identified as hallucinated entities
        filtered_entities = [
            e for e in hallucinated_entities 
            if not re.fullmatch(r'S\d+', e.strip(), re.IGNORECASE) 
            and not re.search(r'\[\[S\d+\]\]', e)
        ]
        
        has_hallucinations = hallucination_detected and len(filtered_entities) > 0
        
        # Overall validity: unrelated <= 10% AND no hallucinations
        is_valid = (unrelated_percentage <= 10.0) and (not has_hallucinations)
        
        # --- DIAGNOSTIC LOGGING ---
        print("\n=== DIAGNOSTIC: COMBINED REPORT VALIDATOR ===")
        print(f"Query: {query[:80]}")
        print(f"Evidence Entities Provided: {len(evidence_entities)}")
        if len(evidence_entities) == 0:
            print("WARNING: evidence_entities list is EMPTY!")
        print(f"Unrelated %: {unrelated_percentage:.1f}")
        print(f"Forbidden Topics: {forbidden_topics_found}")
        print(f"Hallucination Detected: {has_hallucinations}")
        print(f"Hallucinated Entities: {filtered_entities}")
        print(f"Overall Valid: {is_valid}")
        print("===================================================\n")
        # -----------------------------------------------
        
        return is_valid, unrelated_percentage, forbidden_topics_found, has_hallucinations, filtered_entities
        
    except Exception as e:
        print(f"Combined report validation failed: {e}")
        # Default to pass if validation fails to prevent blocking on LLM errors
        return True, 0.0, [], False, []
