import json
import re
from typing import Any, Optional

try:
    import json_repair
except ImportError:
    json_repair = None

class ParseError(Exception):
    pass

def _extract_first_json_object(text: str) -> Optional[str]:
    """Finds the first valid JSON object boundaries in a string using brace counting."""
    start_idx = text.find('{')
    if start_idx == -1:
        return None
        
    brace_count = 0
    in_string = False
    escape_char = False
    
    for i in range(start_idx, len(text)):
        char = text[i]
        
        if escape_char:
            escape_char = False
            continue
            
        if char == '\\':
            escape_char = True
            continue
            
        if char == '"':
            in_string = not in_string
            continue
            
        if not in_string:
            if char == '{':
                brace_count += 1
            elif char == '}':
                brace_count -= 1
                if brace_count == 0:
                    return text[start_idx:i+1]
                    
    return None

def safe_parse_json(content: str, fallback_data=None) -> Any:
    """
    Safely parse JSON from a string, with robust fallbacks:
    1. Check for safety/content filter responses
    2. Strip markdown fences.
    3. Extract first valid JSON object using brace counting.
    4. Remove trailing commas.
    5. Remove JS-style comments.
    6. Fallback to json_repair.
    If parsing completely fails, returns fallback_data or raises ParseError.
    """
    if not content or not content.strip():
        if fallback_data is not None:
            return fallback_data
        raise ParseError("Empty response received from provider")

    # 0. Check for safety/content filter responses
    cleaned = content.strip().lower()
    safety_indicators = ["user safety", "content filter", "safety filter", "blocked", "restricted"]
    if any(indicator in cleaned for indicator in safety_indicators):
        raise ParseError(f"Content filter response received: {content[:200]}...")

    # 1. Strip markdown formatting
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned)
    
    cleaned = cleaned.strip()

    # Fast path attempt
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # 2. Extract first JSON object
    extracted = _extract_first_json_object(cleaned)
    if extracted:
        try:
            return json.loads(extracted)
        except json.JSONDecodeError:
            cleaned = extracted

    # 3. Remove trailing commas
    cleaned = re.sub(r',\s*([\]}])', r'\1', cleaned)
    
    # 4. Remove comments (// and /* */)
    cleaned = re.sub(r'//.*?\n|/\*.*?\*/', '', cleaned, flags=re.DOTALL)
    
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        # 5. json_repair fallback
        if json_repair:
            try:
                decoded = json_repair.loads(cleaned)
                if isinstance(decoded, (dict, list)):
                    return decoded
            except Exception:
                pass
                
        try:
            import sys
            import os
            sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from backend.diagnostic_logger import log_event
            log_event("parser", "parse_error", {"error": str(e), "raw_content": content})
        except Exception:
            pass
            
        if fallback_data is not None:
            return fallback_data
        raise ParseError(f"Failed to parse JSON: {e}. Raw content: {content[:200]}...")
