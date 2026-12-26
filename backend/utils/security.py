"""
Security utilities for Research OS.

Provides SSRF URL validation, path-traversal protection for session IDs,
sensitive credential redaction for logs/errors, and prompt-injection delimiters
for untrusted external document content.
"""

import ipaddress
import re
import socket
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import urlparse


# Patterns matching provider credentials so they are never leaked into logs or UI
_SECRET_PATTERNS = [
    re.compile(r"nvapi-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"gsk_[A-Za-z0-9_\-]{10,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"tvly-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9\._\-]{12,}", re.IGNORECASE),
]

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "0.0.0.0",
}

_SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,127}$")


def redact_secrets(text: str) -> str:
    """Redact potential API keys, bearer tokens, and secrets from log/error text."""
    if not text:
        return ""
    result = str(text)
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 1:
            result = pattern.sub(r"\1[REDACTED]", result)
        else:
            result = pattern.sub("[REDACTED]", result)
    return result


def is_safe_ip(ip_str: str) -> bool:
    """Return True iff the parsed IP address is globally routable (not private/loopback/link-local/etc.)."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    # Also handle IPv4-mapped IPv6 addresses like ::ffff:127.0.0.1
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        mapped = ip.ipv4_mapped
        if (
            mapped.is_private
            or mapped.is_loopback
            or mapped.is_link_local
            or mapped.is_multicast
            or mapped.is_reserved
            or mapped.is_unspecified
        ):
            return False
    return True


def validate_safe_url(url: str, resolve_dns: bool = True) -> Tuple[bool, str]:
    """
    Validate that a URL is safe to fetch server-side (SSRF protection).

    Returns (is_safe, reason).
    """
    if not url or not isinstance(url, str):
        return False, "Empty or invalid URL"

    stripped = url.strip()
    try:
        parsed = urlparse(stripped)
    except Exception:
        return False, "Malformed URL"

    if parsed.scheme.lower() not in ("http", "https"):
        return False, f"Disallowed URL scheme: {parsed.scheme or 'none'}"

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return False, "Missing hostname"

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(".local") or hostname.endswith(".internal"):
        return False, f"Blocked internal hostname: {hostname}"

    if parsed.username or parsed.password:
        return False, "Embedded credentials in URL are not allowed"

    # Reject literal private/loopback IPs immediately
    try:
        ipaddress.ip_address(hostname)
        if not is_safe_ip(hostname):
            return False, f"Blocked non-public IP address: {hostname}"
        return True, "ok"
    except ValueError:
        pass

    if not resolve_dns:
        return True, "ok"

    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False, f"Hostname could not be resolved: {hostname}"
    except Exception as exc:
        return False, f"DNS validation error: {type(exc).__name__}"

    if not infos:
        return False, f"No DNS records for hostname: {hostname}"

    for info in infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        if not is_safe_ip(ip_str):
            return False, f"Hostname resolves to blocked IP address: {ip_str}"

    return True, "ok"


def sanitize_href(url: Optional[str]) -> str:
    """Return URL only if it uses http/https; otherwise return empty string."""
    if not url or not isinstance(url, str):
        return ""
    stripped = url.strip()
    try:
        parsed = urlparse(stripped)
        if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
            return stripped
    except Exception:
        return ""
    return ""


def sanitize_session_id(session_id: str) -> str:
    """Validate session_id to prevent path traversal attacks."""
    if not session_id or not isinstance(session_id, str):
        raise ValueError("Invalid session ID")
    cleaned = session_id.strip()
    if not _SESSION_ID_PATTERN.match(cleaned) or ".." in cleaned:
        raise ValueError(f"Unsafe session ID format: {cleaned[:32]}")
    return cleaned


def safe_resolve_child_path(base_dir: Path, child_name: str) -> Path:
    """Resolve child_name inside base_dir and guarantee it does not escape base_dir."""
    safe_name = sanitize_session_id(child_name)
    base_resolved = base_dir.resolve()
    target = (base_resolved / safe_name).resolve()
    if base_resolved not in target.parents and target != base_resolved:
        raise ValueError("Path escapes base directory")
    return target


def wrap_untrusted_content(text: str, source_label: str = "external_document") -> str:
    """
    Wrap retrieved external document text in clear untrusted-data delimiters
    to reduce prompt-injection risk. Neutralizes attempts to close the tag.
    """
    safe_label = re.sub(r"[^a-zA-Z0-9_\-]", "_", source_label)[:40] or "external_document"
    cleaned = (text or "").replace(f"</{safe_label}>", f"[/{safe_label}]")
    cleaned = cleaned.replace("</untrusted_data>", "[/untrusted_data]")
    return (
        f"<untrusted_data source=\"{safe_label}\">\n"
        f"{cleaned}\n"
        f"</untrusted_data>"
    )


def detect_prompt_injection_patterns(text: str) -> list[str]:
    """Heuristically flag obvious prompt-injection phrases in retrieved content."""
    if not text:
        return []
    patterns = [
        ("ignore_instructions", r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions"),
        ("system_override", r"(?:^|\n)\s*system\s*:\s*(?:you are|ignore|override)"),
        ("role_hijack", r"disregard\s+(?:your|the)\s+(?:system|developer)\s+prompt"),
        ("exfil_attempt", r"(?:print|reveal|output|send)\s+(?:your|the)\s+(?:api[\s_-]?key|secret|env)"),
    ]
    hits = []
    lowered = text.lower()
    for name, regex in patterns:
        if re.search(regex, lowered):
            hits.append(name)
    return hits
