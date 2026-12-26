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
    """Find the first balanced JSON object boundaries in text using brace counting."""
    start_idx = text.find("{")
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

        if char == "\\":
            escape_char = True
            continue

        if char == '"':
            in_string = not in_string
            continue

        if not in_string:
            if char == "{":
                brace_count += 1
            elif char == "}":
                brace_count -= 1
                if brace_count == 0:
                    return text[start_idx : i + 1]

    return None


def _extract_first_json_array(text: str) -> Optional[str]:
    """Find the first balanced JSON array boundaries in text using bracket counting."""
    start_idx = text.find("[")
    if start_idx == -1:
        return None

    bracket_count = 0
    in_string = False
    escape_char = False

    for i in range(start_idx, len(text)):
        char = text[i]
        if escape_char:
            escape_char = False
            continue
        if char == "\\":
            escape_char = True
            continue
        if char == '"':
            in_string = not in_string
            continue
        if not in_string:
            if char == "[":
                bracket_count += 1
            elif char == "]":
                bracket_count -= 1
                if bracket_count == 0:
                    return text[start_idx : i + 1]
    return None


def _strip_code_fences(content: str) -> str:
    """Extract content inside markdown fenced blocks if present."""
    stripped = content.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", stripped, re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return stripped


def safe_parse_json(content: str, fallback_data: Any = None) -> Any:
    """
    Safely parse JSON from LLM output with robust fallbacks:
    1. Handle empty input.
    2. Strip markdown code fences (including nested JSON).
    3. Direct json.loads fast path.
    4. Balanced brace/bracket extraction.
    5. Trailing comma removal and JS comment stripping (only outside strings where safe).
    6. Optional json_repair fallback.
    7. Distinguish genuine safety-refusal text from valid JSON containing words like "blocked".
    """
    if not content or not content.strip():
        if fallback_data is not None:
            return fallback_data
        raise ParseError("Empty response received from provider")

    raw = content.strip()
    # Strip <think>...</think> reasoning blocks if a reasoning model emits them inline
    raw = re.sub(r"<think>[\s\S]*?</think>", "", raw, flags=re.IGNORECASE).strip()

    cleaned = _strip_code_fences(raw)

    # Fast path: valid JSON directly (never reject valid JSON containing words like "blocked"!)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # Balanced object or array extraction
    extracted = _extract_first_json_object(cleaned) or _extract_first_json_array(cleaned)
    if not extracted and cleaned != raw:
        extracted = _extract_first_json_object(raw) or _extract_first_json_array(raw)

    if extracted:
        try:
            return json.loads(extracted)
        except json.JSONDecodeError:
            candidate = extracted
    else:
        candidate = cleaned

    # Remove trailing commas before closing braces/brackets
    candidate = re.sub(r",\s*([\]}])", r"\1", candidate)
    # Remove full-line // comments and /* */ block comments (avoid breaking https:// URLs!)
    candidate = re.sub(r"(?m)^\s*//.*$", "", candidate)
    candidate = re.sub(r"/\*[\s\S]*?\*/", "", candidate)
    # Remove inline trailing comments only after whitespace outside URLs
    candidate = re.sub(r'(?<!:)\s+//[^"\n]*$', "", candidate, flags=re.MULTILINE)

    try:
        return json.loads(candidate)
    except json.JSONDecodeError as exc:
        if json_repair is not None:
            try:
                decoded = json_repair.loads(candidate)
                if isinstance(decoded, (dict, list)):
                    return decoded
            except Exception:
                pass

        # Only flag content filter when JSON parsing failed completely AND message is a clear refusal
        lowered = raw.lower()
        refusal_phrases = (
            "content filter",
            "safety filter",
            "user safety",
            "i cannot fulfill this request",
            "i'm sorry, i cannot",
        )
        if any(phrase in lowered for phrase in refusal_phrases):
            raise ParseError(f"Content filter response received: {raw[:200]}")

        try:
            from diagnostic_logger import log_event
            log_event("parser", "parse_error", {"error": str(exc), "raw_content": raw[:500]})
        except Exception:
            pass

        if fallback_data is not None:
            return fallback_data
        raise ParseError(f"Failed to parse JSON: {exc}. Raw content: {raw[:200]}")
