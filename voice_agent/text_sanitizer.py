"""Sanitizes Antigravity Markdown/plugin output for natural TTS playback."""

from __future__ import annotations

import re

from pc_bridge.redaction import redact_text

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_CLAUDE_MEM_RE = re.compile(
    r"(?:Note that claude-mem cannot save memories right now\s*\([^)]*\),?\s*(?:and\s*)?|Quick heads-up before we start:\s*claude-mem[^\n]*That aside,\s*|> ⚠️ claude-mem outage:[^\n]*(?:\n>[^\n]*)*\n*)",
    re.IGNORECASE | re.DOTALL,
)
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def sanitize_for_speech(text: str) -> str:
    """Strip markdown formatting, file:// URLs, and plugin noise for TTS."""
    if not text:
        return ""
    cleaned = _CLAUDE_MEM_RE.sub("", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _CODE_FENCE_RE.sub(" code block omitted ", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("**", "").replace("*", "")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    return redact_text(cleaned.strip())
