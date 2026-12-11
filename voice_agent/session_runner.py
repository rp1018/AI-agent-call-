"""LiveKit Room + AgentSession runner for RP CALL."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

from livekit import rtc
from livekit.agents import Agent, AgentSession
from livekit.plugins import silero

from .antigravity_llm import AntigravityLLM, AntigravityTurnTransport
from .config import VoiceAgentSettings, get_voice_settings
from .stt_whisper import FasterWhisperSTT
from .tts_piper import PiperTTS

DATA_TOPIC = "rp_call"


class VoiceCallRunner:
    """Manages a LiveKit Room connection and AgentSession for a single RP CALL."""

    def __init__(
        self,
        *,
        call_id: str,
        livekit_url: str,
        agent_token: str,
        transport: AntigravityTurnTransport,
        voice_settings: VoiceAgentSettings | None = None,
        initial_greeting: str | None = None,
        on_approval_decision: Callable[[str, str, str | None], Awaitable[None]] | None = None,
        on_remote_cancel: Callable[[str], Awaitable[None]] | None = None,
    ):
        self.call_id = call_id
        self.livekit_url = livekit_url
        self.agent_token = agent_token
        self.transport = transport
        self.settings = voice_settings or get_voice_settings()
        self.initial_greeting = initial_greeting
        self.on_approval_decision = on_approval_decision
        self.on_remote_cancel = on_remote_cancel

        self.room = rtc.Room()
        self.session: AgentSession | None = None
        self._closed = False

    async def publish_data_event(self, event_type: str, payload: dict[str, Any]):
        if self._closed or not self.room.isconnected():
            return
        msg = json.dumps({"type": event_type, "call_id": self.call_id, **payload})
        try:
            await self.room.local_participant.publish_data(
                msg.encode("utf-8"),
                reliable=True,
                topic=DATA_TOPIC,
            )
        except Exception:
            pass

    async def start(self):
        @self.room.on("data_received")
        def _on_data(packet: rtc.DataPacket):
            asyncio.create_task(self._handle_data_packet(packet))

        @self.room.on("disconnected")
        def _on_disconnected(_reason: Any):
            asyncio.create_task(self.publish_data_event("room_disconnected", {}))

        await self.room.connect(self.livekit_url, self.agent_token)

        vad = silero.VAD.load()
        stt_plugin = FasterWhisperSTT(
            model_size=self.settings.rp_whisper_model,
            device=self.settings.rp_whisper_device,
            compute_type=self.settings.rp_whisper_compute_type,
            language=self.settings.rp_whisper_language,
        )
        tts_plugin = PiperTTS(
            model_path=self.settings.rp_piper_model_path,
            config_path=self.settings.rp_piper_config_path,
        )

        async def _on_task_progress(update: dict[str, Any]):
            await self.publish_data_event(
                "task_progress",
                {
                    "update_type": update.get("sessionUpdate"),
                    "tool_call_id": update.get("toolCallId"),
                    "title": update.get("title"),
                    "kind": update.get("kind"),
                    "status": update.get("status"),
                },
            )

        async def _on_agent_delta(delta: str):
            await self.publish_data_event(
                "transcript",
                {"speaker": "agent", "text": delta, "is_final": False},
            )

        antigravity_llm = AntigravityLLM(
            call_id=self.call_id,
            transport=self.transport,
            voice_system_hint=self.settings.rp_voice_system_hint,
            on_task_progress=_on_task_progress,
            on_agent_delta=_on_agent_delta,
        )

        self.session = AgentSession(
            vad=vad,
            stt=stt_plugin,
            llm=antigravity_llm,
            tts=tts_plugin,
            allow_interruptions=True,
            min_interruption_duration=0.6,
            min_interruption_words=2,
        )

        @self.session.on("user_input_transcribed")
        def _on_user_transcribed(ev: Any):
            transcript = getattr(ev, "transcript", "")
            is_final = bool(getattr(ev, "is_final", True))
            if transcript:
                asyncio.create_task(
                    self.publish_data_event(
                        "transcript",
                        {"speaker": "user", "text": transcript, "is_final": is_final},
                    )
                )

        @self.session.on("agent_state_changed")
        def _on_agent_state(ev: Any):
            new_state = getattr(ev, "new_state", None)
            asyncio.create_task(
                self.publish_data_event(
                    "agent_state",
                    {"state": str(new_state)},
                )
            )

        agent = Agent(
            instructions=self.settings.rp_voice_system_hint,
        )
        await self.session.start(room=self.room, agent=agent)
        if self.initial_greeting:
            await self.publish_data_event(
                "transcript",
                {"speaker": "agent", "text": self.initial_greeting, "is_final": True},
            )
            await self.session.say(self.initial_greeting, allow_interruptions=True)

    async def _handle_data_packet(self, packet: rtc.DataPacket):
        if packet.topic != DATA_TOPIC:
            return
        try:
            data = json.loads(packet.data.decode("utf-8"))
        except Exception:
            return
        msg_type = data.get("type")
        if msg_type == "approval_decision" and self.on_approval_decision:
            await self.on_approval_decision(
                str(data.get("approval_id", "")),
                str(data.get("decision", "reject")),
                data.get("option_id"),
            )
        elif msg_type == "cancel_task" and self.on_remote_cancel:
            await self.on_remote_cancel(self.call_id)

    async def close(self):
        self._closed = True
        if self.session is not None:
            try:
                await self.session.aclose()
            except Exception:
                pass
        if self.room.isconnected():
            try:
                await self.room.disconnect()
            except Exception:
                pass
