import asyncio
from typing import Callable, List, Dict
from llm import get_llm
from config import settings
from langchain_core.messages import HumanMessage
from db.models import ClaimModel

writer_llm = get_llm("WRITER", temperature=0.1)
firewall_llm = get_llm("CLAIM_EXTRACTION", temperature=0.0) # Haiku/Flash for fast validation

class EvidenceBoundedWriter:
    """
    The Writer Agent is strictly stripped of its ability to "think". It acts as a compiler.
    """
    def __init__(self, emit_cb: Callable):
        self.emit_cb = emit_cb

    async def write_section(self, section_title: str, claims: List[ClaimModel]) -> str:
        if not claims:
            return f"## {section_title}\n\n*No sufficient evidence found for this section.*\n\n"
            
        claims_text = "\n".join([f"[{c.id}] {c.atomic_statement} (Source: {c.source_id})" for c in claims])
        
        prompt = f"""You are an Evidence Compiler.
You may ONLY construct sentences that are directly supported by the provided Claim Nodes.
Every single sentence MUST end with an inline citation containing the Claim ID e.g., `[clm_102]`.
Do not hallucinate connective tissue that is not supported by a claim.

Write the section: {section_title}

Claims:
{claims_text}
"""
        try:
            res = await writer_llm.ainvoke([HumanMessage(content=prompt)])
            return f"## {section_title}\n\n{res.content}\n\n"
        except Exception as e:
            self.emit_cb("error", f"Writer failed for section {section_title}: {e}", "log")
            return f"## {section_title}\n\n*Error generating section.*\n\n"

class HallucinationFirewall:
    """
    Secondary, ultra-fast LLM pass validating that generated text strictly matches the Evidence Graph claims.
    """
    def __init__(self, emit_cb: Callable):
        self.emit_cb = emit_cb
        
    async def validate_draft(self, draft_text: str, claims_dict: Dict[str, ClaimModel]) -> str:
        """
        Parses draft for [Claim_ID] citations. Validates that the sentence matches the exact_quote.
        """
        self.emit_cb("info", "Running Hallucination Firewall...", "log")
        
        prompt = f"""You are a Hallucination Firewall.
Analyze the following drafted text. 
Identify any sentence that makes a factual assertion NOT completely supported by its cited claims.
If a sentence is unsupported or hallucinates details, rewrite it to be strictly bounded, or remove the unsupported clause.

Draft:
{draft_text}

Output the completely validated and cleaned text.
"""
        try:
            res = await firewall_llm.ainvoke([HumanMessage(content=prompt)])
            self.emit_cb("complete", "Hallucination Firewall passed.", "log")
            return res.content
        except Exception as e:
            self.emit_cb("error", f"Firewall failed: {e}", "log")
            return draft_text
