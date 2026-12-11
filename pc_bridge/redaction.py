"""Secret and credential redaction for transcripts, approvals, and audit logs."""

from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|api_key|apikey|authorization|credential|private_key)",
    re.IGNORECASE,
)

_SECRET_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(AIza[0-9A-Za-z_\-]{20,})\b"), "[REDACTED_GOOGLE_KEY]"),
    (
        re.compile(
            r"((?:PASSWORD|SECRET|TOKEN|API_KEY|LIVEKIT_API_SECRET|RP_BRIDGE_SECRET|RP_CLIENT_BEARER_TOKEN)\s*[=:]\s*)([^\s\"']+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
]


def redact_text(text: str) -> str:
    if not text:
        return text
    out = text
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def redact_value(val: Any) -> Any:
    if isinstance(val, str):
        return redact_text(val)
    if isinstance(val, list):
        return [redact_value(v) for v in val]
    if isinstance(val, dict):
        cleaned: dict[str, Any] = {}
        for k, v in val.items():
            if _SENSITIVE_KEY_RE.search(str(k)):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_value(v)
        return cleaned
    return val
