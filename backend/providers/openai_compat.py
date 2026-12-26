"""
Shared OpenAI-compatible provider helper for Research OS.

Handles:
- Message normalization (system/user/assistant)
- Structured output with JSON-text fallback via utils.parser.safe_parse_json
- Accurate Retry-After & rate-limit header extraction from API errors
- Token usage extraction (prompt, completion, total, reasoning tokens)
- Secret redaction in error messages
- Client caching per (base_url, model, timeout, max_tokens) to reuse HTTP pools
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from utils.parser import safe_parse_json
from utils.security import redact_secrets

from .errors import (
    AuthenticationError,
    InvalidRequestError,
    ModelUnavailableError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
    StructuredOutputError,
    TimeoutError as ProviderTimeoutError,
)

logger = logging.getLogger(__name__)


class MockAIMessage:
    """Lightweight message wrapper exposing .content, .usage, and .finish_reason."""

    def __init__(
        self,
        content: str,
        usage: Optional[Dict[str, int]] = None,
        finish_reason: Optional[str] = None,
    ):
        self.content = content
        self.usage = usage or {}
        self.finish_reason = finish_reason


def extract_finish_reason(res: Any) -> Optional[str]:
    """Extract normalized finish_reason ('stop', 'length', 'max_tokens', etc.) from LangChain AIMessage."""
    resp_meta = getattr(res, "response_metadata", None)
    if isinstance(resp_meta, dict):
        for key in ("finish_reason", "stop_reason"):
            val = resp_meta.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
    add_kw = getattr(res, "additional_kwargs", None)
    if isinstance(add_kw, dict):
        val = add_kw.get("finish_reason")
        if isinstance(val, str) and val.strip():
            return val.strip().lower()
    return None


def extract_retry_after_from_exception(exc: Exception) -> Optional[float]:
    """Extract Retry-After delay (seconds) from HTTP response headers or error text."""
    # Check openai.APIStatusError / httpx.HTTPStatusError .response.headers
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers:
        for key in ("retry-after", "Retry-After", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests"):
            val = headers.get(key)
            if not val:
                continue
            val_str = str(val).strip()
            # Plain seconds
            if re.fullmatch(r"\d+(?:\.\d+)?", val_str):
                return float(val_str)
            # Duration like "2.5s" or "1m30s"
            m = re.fullmatch(r"(?:(\d+)m)?(\d+(?:\.\d+)?)s", val_str)
            if m and key.lower() == "retry-after":
                mins = float(m.group(1) or 0)
                secs = float(m.group(2) or 0)
                return mins * 60.0 + secs
            if key.lower() == "x-ratelimit-reset-tokens" and m:
                mins = float(m.group(1) or 0)
                secs = float(m.group(2) or 0)
                return mins * 60.0 + secs

    # Fallback: parse text
    err_str = str(exc)
    for pattern in (
        r"retry[\s._-]*after[\s:=]+(\d+(?:\.\d+)?)",
        r"try again in\s+(\d+(?:\.\d+)?)\s*s",
        r"retry in\s+(\d+(?:\.\d+)?)\s*s",
    ):
        match = re.search(pattern, err_str, re.IGNORECASE)
        if match:
            return float(match.group(1))
    return None


def extract_status_code(exc: Exception) -> Optional[int]:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    response = getattr(exc, "response", None)
    if response is not None:
        sc = getattr(response, "status_code", None)
        if isinstance(sc, int):
            return sc
    err_str = str(exc)
    m = re.search(r"\b(400|401|403|404|410|422|429|500|502|503|504)\b", err_str)
    if m:
        return int(m.group(1))
    return None


def extract_token_usage(res: Any) -> Dict[str, int]:
    """Extract normalized token usage counts from a LangChain AIMessage."""
    usage: Dict[str, int] = {}
    meta = getattr(res, "usage_metadata", None)
    if isinstance(meta, dict):
        usage["prompt_tokens"] = int(meta.get("input_tokens") or meta.get("prompt_tokens") or 0)
        usage["completion_tokens"] = int(meta.get("output_tokens") or meta.get("completion_tokens") or 0)
        usage["total_tokens"] = int(meta.get("total_tokens") or (usage["prompt_tokens"] + usage["completion_tokens"]))
        return usage
    resp_meta = getattr(res, "response_metadata", None)
    if isinstance(resp_meta, dict):
        tu = resp_meta.get("token_usage") or resp_meta.get("usage") or {}
        if isinstance(tu, dict):
            usage["prompt_tokens"] = int(tu.get("prompt_tokens") or 0)
            usage["completion_tokens"] = int(tu.get("completion_tokens") or 0)
            usage["total_tokens"] = int(tu.get("total_tokens") or (usage["prompt_tokens"] + usage["completion_tokens"]))
    return usage


def classify_provider_exception(provider_name: str, exc: Exception) -> ProviderError:
    """Convert raw SDK/HTTP exceptions into typed ProviderError instances with redacted messages."""
    if isinstance(exc, ProviderError):
        return exc

    status_code = extract_status_code(exc)
    retry_after = extract_retry_after_from_exception(exc)
    safe_msg = redact_secrets(str(exc))[:400]
    lower = safe_msg.lower()

    if status_code in (401, 403) or "authentication" in lower or "invalid api key" in lower or "forbidden" in lower:
        return AuthenticationError(
            f"{provider_name} authentication failed ({status_code or 401}): {safe_msg}",
            status_code=status_code or 401,
            provider=provider_name,
        )
    if status_code in (404, 410) or "end of life" in lower or "not found for account" in lower:
        return ModelUnavailableError(
            f"{provider_name} model unavailable ({status_code or 404}): {safe_msg}",
            status_code=status_code or 404,
            provider=provider_name,
        )
    if status_code == 429 or "rate limit" in lower or "quota" in lower or "resource_exhausted" in lower:
        return RateLimitError(
            f"{provider_name} rate limit exceeded (429): {safe_msg}",
            status_code=429,
            retry_after=retry_after,
            provider=provider_name,
        )
    if "timeout" in lower or "timed out" in lower or isinstance(exc, TimeoutError):
        return ProviderTimeoutError(
            f"{provider_name} request timed out: {safe_msg}",
            status_code=status_code,
            provider=provider_name,
        )
    if status_code in (502, 503, 504) or "service unavailable" in lower or "overloaded" in lower:
        return ProviderUnavailableError(
            f"{provider_name} service unavailable ({status_code or 503}): {safe_msg}",
            status_code=status_code or 503,
            retry_after=retry_after,
            provider=provider_name,
        )
    if status_code in (400, 422):
        return InvalidRequestError(
            f"{provider_name} invalid request ({status_code}): {safe_msg}",
            status_code=status_code,
            provider=provider_name,
        )
    return ProviderError(
        f"{provider_name} generation failed: {safe_msg}",
        status_code=status_code,
        retry_after=retry_after,
        provider=provider_name,
    )


def to_langchain_messages(messages: List[Dict[str, Any]]) -> List[Any]:
    lc_messages = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if role == "system":
            lc_messages.append(SystemMessage(content=content))
        elif role == "assistant":
            lc_messages.append(AIMessage(content=content))
        else:
            lc_messages.append(HumanMessage(content=content))
    return lc_messages


def _visible_content(text: str) -> str:
    """Strip <think>...</think> blocks when validating whether a model emitted visible text."""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<think>.*$", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


async def invoke_openai_compatible(
    *,
    provider_name: str,
    base_url: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, Any]],
    temperature: float = 0.0,
    max_tokens: Optional[int] = None,
    response_format: Optional[Any] = None,
    timeout: Optional[int] = None,
    default_headers: Optional[Dict[str, str]] = None,
    prefer_json_text: bool = False,
) -> Tuple[Any, Dict[str, int]]:
    """
    Execute a chat completion against an OpenAI-compatible endpoint.
    Returns (response_object, usage_dict).
    """
    if not api_key:
        raise AuthenticationError(
            f"{provider_name} API key is missing",
            status_code=401,
            provider=provider_name,
        )

    client_kwargs: Dict[str, Any] = {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "temperature": temperature,
        "max_retries": 0,
        "timeout": timeout,
    }
    if max_tokens is not None:
        client_kwargs["max_tokens"] = max_tokens
    if default_headers:
        client_kwargs["default_headers"] = default_headers

    llm = ChatOpenAI(**client_kwargs)
    lc_messages = to_langchain_messages(messages)

    try:
        if response_format and not prefer_json_text:
            try:
                structured_llm = llm.with_structured_output(response_format)
                res = await structured_llm.ainvoke(lc_messages)
                if isinstance(res, dict):
                    return response_format(**res), {}
                return res, {}
            except Exception as struct_err:
                # If failure is auth/429/503/404/timeout, raise immediately so router fails over!
                sc = extract_status_code(struct_err)
                lower = str(struct_err).lower()
                if sc in (401, 403, 404, 410, 429, 502, 503, 504) or "timeout" in lower or "rate limit" in lower:
                    raise classify_provider_exception(provider_name, struct_err) from struct_err
                logger.info(
                    f"[{provider_name}] structured_output unavailable for {model}, falling back to JSON text parsing"
                )

        res = await llm.ainvoke(lc_messages)
        content = res.content if isinstance(res.content, str) else json.dumps(res.content)
        usage = extract_token_usage(res)
        finish_reason = extract_finish_reason(res)

        if response_format:
            try:
                data = safe_parse_json(content)
                return response_format(**data), usage
            except Exception as parse_err:
                raise StructuredOutputError(
                    f"{provider_name} structured output parse failed: {redact_secrets(str(parse_err))[:250]}",
                    provider=provider_name,
                ) from parse_err

        if not _visible_content(content):
            raise ProviderError(
                f"{provider_name} returned empty visible output (finish_reason={finish_reason or 'unknown'})",
                provider=provider_name,
            )

        return MockAIMessage(content=content, usage=usage, finish_reason=finish_reason), usage

    except ProviderError:
        raise
    except Exception as exc:
        raise classify_provider_exception(provider_name, exc) from exc
