"""Sanitizes Antigravity Markdown/plugin output for natural TTS playback."""

from __future__ import annotations

import re

from pc_bridge.redaction import redact_text

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def sanitize_for_speech(text: str) -> str:
    """Strip markdown formatting and file:// URLs for natural TTS playback."""
    if not text:
        return ""
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _CODE_FENCE_RE.sub(" code block omitted ", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("**", "").replace("*", "")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    return redact_text(cleaned.strip())
