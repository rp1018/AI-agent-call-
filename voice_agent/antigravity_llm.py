"""Custom LiveKit LLM adapter forwarding turns to the Antigravity ACP bridge."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Awaitable, Callable, Protocol

from livekit.agents import APIConnectOptions, NOT_GIVEN, NotGivenOr, llm

from .text_sanitizer import sanitize_for_speech


class AntigravityTurnTransport(Protocol):
    """Bridge interface connecting AntigravityLLM to an active ACP session."""

    async def run_turn_streaming(
        self,
        call_id: str,
        prompt_text: str,
        on_text_delta: Callable[[str], Awaitable[None]],
        on_tool_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]: ...

    async def cancel_turn(self, call_id: str) -> None: ...


def extract_latest_user_text(chat_ctx: llm.ChatContext) -> str:
    """Extract the most recent user message text from LiveKit ChatContext."""
    items = getattr(chat_ctx, "items", []) or []
    for item in reversed(items):
        if getattr(item, "role", None) != "user":
            continue
        text_content = getattr(item, "text_content", None)
        if callable(text_content):
            val = text_content()
            if val:
                return str(val).strip()
        elif isinstance(text_content, str) and text_content.strip():
            return text_content.strip()

        content = getattr(item, "content", None)
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict) and part.get("text"):
                    parts.append(str(part["text"]))
                elif hasattr(part, "text") and getattr(part, "text"):
                    parts.append(str(getattr(part, "text")))
            joined = " ".join(p.strip() for p in parts if p and p.strip())
            if joined:
                return joined
    return ""


class AntigravityLLM(llm.LLM):
    """LiveKit LLM adapter backed exclusively by Antigravity ACP."""

    def __init__(
        self,
        *,
        call_id: str,
        transport: AntigravityTurnTransport,
        voice_system_hint: str = "",
        on_task_progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_agent_delta: Callable[[str], Awaitable[None]] | None = None,
    ):
        super().__init__()
        self._call_id = call_id
        self._transport = transport
        self._voice_system_hint = voice_system_hint.strip()
        self._on_task_progress = on_task_progress
        self._on_agent_delta = on_agent_delta
        self._first_turn = True

    @property
    def model(self) -> str:
        return "antigravity-acp"

    @property
    def provider(self) -> str:
        return "antigravity-local-bridge"

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = APIConnectOptions(),
        parallel_tool_calls: NotGivenOr[bool] = NOT_GIVEN,
        tool_choice: NotGivenOr[llm.ToolChoice] = NOT_GIVEN,
        extra_kwargs: NotGivenOr[dict[str, Any]] = NOT_GIVEN,
    ) -> llm.LLMStream:
        user_text = extract_latest_user_text(chat_ctx)
        if self._first_turn and self._voice_system_hint and user_text:
            prompt_text = f"[Voice Call Context: {self._voice_system_hint}]\n\nUser: {user_text}"
            self._first_turn = False
        else:
            prompt_text = user_text

        effective_conn = APIConnectOptions(
            max_retry=0,
            timeout=max(conn_options.timeout, 120.0),
        )

        return _AntigravityLLMStream(
            llm_instance=self,
            call_id=self._call_id,
            prompt_text=prompt_text,
            transport=self._transport,
            on_task_progress=self._on_task_progress,
            on_agent_delta=self._on_agent_delta,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=effective_conn,
        )


class _AntigravityLLMStream(llm.LLMStream):
    def __init__(
        self,
        *,
        llm_instance: AntigravityLLM,
        call_id: str,
        prompt_text: str,
        transport: AntigravityTurnTransport,
        on_task_progress: Callable[[dict[str, Any]], Awaitable[None]] | None,
        on_agent_delta: Callable[[str], Awaitable[None]] | None,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        conn_options: APIConnectOptions,
    ):
        super().__init__(
            llm_instance, chat_ctx=chat_ctx, tools=tools, conn_options=conn_options
        )
        self._call_id = call_id
        self._prompt_text = prompt_text
        self._transport = transport
        self._on_task_progress = on_task_progress
        self._on_agent_delta = on_agent_delta

    async def _run(self) -> None:
        if not self._prompt_text:
            return

        chunk_id = str(uuid.uuid4())
        # Buffer briefly on sentence/phrase boundaries or markdown links so TTS sounds natural
        # while still streaming as chunks arrive without waiting for full turn completion.
        pending_buf = ""

        async def flush_spoken(force: bool = False):
            nonlocal pending_buf
            if not pending_buf:
                return
            # Avoid cutting inside an incomplete markdown link `[text](url)`
            if not force and ("[" in pending_buf and "]" not in pending_buf):
                return
            if not force and ("](" in pending_buf and ")" not in pending_buf.split("](", 1)[1]):
                return
            if not force and pending_buf.startswith("Note that claude-mem") and ")" not in pending_buf:
                return

            spoken = sanitize_for_speech(pending_buf)
            pending_buf = ""
            if not spoken:
                return
            # Add trailing space so consecutive chunks don't glue words together
            if not spoken.endswith((" ", "\n")):
                spoken += " "
            self._event_ch.send_nowait(
                llm.ChatChunk(
                    id=chunk_id,
                    delta=llm.ChoiceDelta(role="assistant", content=spoken),
                )
            )
            if self._on_agent_delta:
                await self._on_agent_delta(spoken)

        async def on_text_delta(delta: str):
            nonlocal pending_buf
            pending_buf += delta
            # Flush on sentence punctuation or every ~60 chars at a space
            if any(p in pending_buf for p in (". ", "? ", "! ", "\n")) or (
                len(pending_buf) >= 60 and " " in pending_buf
            ):
                await flush_spoken(force=False)

        async def on_tool_event(update: dict[str, Any]):
            if self._on_task_progress:
                await self._on_task_progress(update)

        try:
            await self._transport.run_turn_streaming(
                self._call_id,
                self._prompt_text,
                on_text_delta,
                on_tool_event,
            )
            await flush_spoken(force=True)
        except asyncio.CancelledError:
            await self._transport.cancel_turn(self._call_id)
            raise
