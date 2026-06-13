import json
import re

class ParseError(Exception):
    pass

def safe_parse_json(content: str, fallback_data=None):
    """
    Safely parse JSON from a string, stripping markdown blocks if present.
    If parsing fails, returns fallback_data or raises ParseError.
    """
    if not content or not content.strip():
        if fallback_data is not None:
            return fallback_data
        raise ParseError("Empty response received from provider")

    # Strip markdown formatting
    cleaned = content.strip()
    if cleaned.startswith("```"):
        # Remove first line (e.g. ```json)
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        # Remove trailing ```
        cleaned = re.sub(r"\n?```$", "", cleaned)
    
    cleaned = cleaned.strip()
    
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        if fallback_data is not None:
            return fallback_data
        raise ParseError(f"Failed to parse JSON: {e}. Raw content: {content[:200]}...")
