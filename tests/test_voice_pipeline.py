"""Phase 3 tests: Piper TTS, faster-whisper STT, Silero VAD, AntigravityLLM, and E2E audio->ACP->audio."""

import asyncio
import json
import os
from pathlib import Path

import psutil
import pytest
from livekit import rtc
from livekit.agents import APIConnectOptions, llm, stt
from livekit.plugins import silero

from pc_bridge.bridge import PcBridgeService
from pc_bridge.config import BridgeSettings
from voice_agent.antigravity_llm import AntigravityLLM, extract_latest_user_text
from voice_agent.config import VoiceAgentSettings
from voice_agent.stt_whisper import FasterWhisperSTT
from voice_agent.text_sanitizer import sanitize_for_speech
from voice_agent.tts_piper import PiperTTS

DISPOSABLE_WS = Path(r"D:\RP\RP test project\rp call\poc\disposable_ws")


def test_text_sanitizer_strips_markdown_and_noise():
    raw = (
        'Note that claude-mem cannot save memories right now (missing login), '
        'and [sample.txt](file:///D:/test/sample.txt) contains `hello`.\n'
        '```python\nprint("hi")\n```'
    )
    cleaned = sanitize_for_speech(raw)
    assert "claude-mem" not in cleaned
    assert "file:///" not in cleaned
    assert "sample.txt" in cleaned
    assert "hello" in cleaned
    assert "code block omitted" in cleaned


@pytest.mark.asyncio
async def test_piper_tts_and_faster_whisper_roundtrip_and_vad():
    vs = VoiceAgentSettings()
    tts_plugin = PiperTTS(
        model_path=vs.rp_piper_model_path,
        config_path=vs.rp_piper_config_path,
    )
    stt_plugin = FasterWhisperSTT(
        model_size="base",
        device="cpu",
        compute_type="int8",
        language="en",
    )
    vad = silero.VAD.load()
    assert vad is not None

    # Synthesize speech with Piper TTS
    stream = tts_plugin.synthesize("Hello Antigravity, please inspect my project.")
    pcm_chunks: list[bytes] = []
    sample_rate = 22050
    async for ev in stream:
        sample_rate = ev.frame.sample_rate
        pcm_chunks.append(bytes(ev.frame.data))
    await stream.aclose()

    full_pcm = b"".join(pcm_chunks)
    assert len(full_pcm) > 10000

    # Feed synthesized audio frame into faster-whisper STT
    samples_per_channel = len(full_pcm) // 2
    frame = rtc.AudioFrame(
        data=full_pcm,
        sample_rate=sample_rate,
        num_channels=1,
        samples_per_channel=samples_per_channel,
    )
    speech_ev = await stt_plugin._recognize_impl(
        frame,
        conn_options=APIConnectOptions(),
    )
    assert speech_ev.type == stt.SpeechEventType.FINAL_TRANSCRIPT
    transcript = speech_ev.alternatives[0].text.lower()
    assert "project" in transcript or "inspect" in transcript


@pytest.mark.asyncio
async def test_tts_and_stt_error_handling():
    bad_tts = PiperTTS(model_path=r"D:\nonexistent\voice.onnx")
    with pytest.raises(FileNotFoundError):
        stream = bad_tts.synthesize("hello")
        async for _ in stream:
            pass

    stt_plugin = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")
    empty_frame = rtc.AudioFrame(
        data=b"\x00\x00" * 100,
        sample_rate=16000,
        num_channels=1,
        samples_per_channel=100,
    )
    ev = await stt_plugin._recognize_impl(empty_frame, conn_options=APIConnectOptions())
    assert ev.alternatives[0].text == ""


@pytest.mark.asyncio
async def test_e2e_audio_stt_to_real_antigravity_acp_to_tts_and_interruption(tmp_path: Path):
    proc = psutil.Process(os.getpid())
    rss_before_mb = proc.memory_info().rss / (1024 * 1024)

    vs = VoiceAgentSettings()
    tts_plugin = PiperTTS(
        model_path=vs.rp_piper_model_path,
        config_path=vs.rp_piper_config_path,
    )
    stt_plugin = FasterWhisperSTT(
        model_size="base",
        device="cpu",
        compute_type="int8",
        language="en",
    )

    bridge_cfg = BridgeSettings(
        rp_bridge_id="voice-e2e-pc",
        rp_allowed_workspaces=str(DISPOSABLE_WS),
        rp_default_workspace=str(DISPOSABLE_WS),
        rp_approval_timeout_seconds=10,
        rp_audit_log_dir=str(tmp_path / "audit"),
        rp_acp_log_path=str(tmp_path / "acp_voice.log"),
    )
    bridge = PcBridgeService(bridge_cfg)
    call_id = "voice-e2e-call-1"

    # Start real ACP session via bridge
    await bridge._start_session(call_id, str(DISPOSABLE_WS))
    assert call_id in bridge.sessions

    tool_events: list[dict] = []
    spoken_deltas: list[str] = []

    async def on_tool(upd: dict):
        tool_events.append(upd)

    async def on_delta(txt: str):
        spoken_deltas.append(txt)

    ag_llm = AntigravityLLM(
        call_id=call_id,
        transport=bridge,
        voice_system_hint=vs.rp_voice_system_hint,
        on_task_progress=on_tool,
        on_agent_delta=on_delta,
    )

    try:
        # 1. Generate real spoken user audio -> transcribe with faster-whisper
        user_tts = tts_plugin.synthesize(
            "Please inspect sample.txt and remember the secret code 404. Reply in one short sentence."
        )
        pcm = bytearray()
        sr = 22050
        async for ev in user_tts:
            sr = ev.frame.sample_rate
            pcm.extend(ev.frame.data)
        await user_tts.aclose()

        user_frame = rtc.AudioFrame(
            data=bytes(pcm),
            sample_rate=sr,
            num_channels=1,
            samples_per_channel=len(pcm) // 2,
        )
        stt_res = await stt_plugin._recognize_impl(user_frame, conn_options=APIConnectOptions())
        transcribed_prompt = stt_res.alternatives[0].text
        print(f"\n[STT TRANSCRIBED] {transcribed_prompt!r}")
        assert len(transcribed_prompt) > 10

        # 2. Send transcribed prompt through AntigravityLLM -> real `agy acp --stdio`
        ctx1 = llm.ChatContext()
        ctx1.add_message(role="user", content=transcribed_prompt)
        assert extract_latest_user_text(ctx1) == transcribed_prompt

        chunks1: list[str] = []
        llm_stream1 = ag_llm.chat(chat_ctx=ctx1)
        async for chunk in llm_stream1:
            if chunk.delta and chunk.delta.content:
                chunks1.append(chunk.delta.content)
        await llm_stream1.aclose()

        reply1 = "".join(chunks1).strip()
        assert len(reply1) > 0
        assert any(e.get("sessionUpdate") == "tool_call" for e in tool_events)

        # 3. Synthesize Antigravity's spoken reply with Piper TTS
        reply_tts = tts_plugin.synthesize(reply1)
        reply_pcm = bytearray()
        async for ev in reply_tts:
            reply_pcm.extend(ev.frame.data)
        await reply_tts.aclose()
        assert len(reply_pcm) > 5000

        # 4. Multi-turn continuity
        ctx2 = llm.ChatContext()
        ctx2.add_message(role="user", content="What code did I ask you to remember?")
        chunks2: list[str] = []
        llm_stream2 = ag_llm.chat(chat_ctx=ctx2)
        async for chunk in llm_stream2:
            if chunk.delta and chunk.delta.content:
                chunks2.append(chunk.delta.content)
        await llm_stream2.aclose()
        reply2 = "".join(chunks2).lower()
        assert "404" in reply2 or "four zero four" in reply2 or "delta" in reply2

        # 5. Interruption / cancellation
        ctx3 = llm.ChatContext()
        ctx3.add_message(
            role="user",
            content="Write a very detailed 500 word essay on distributed consensus algorithms.",
        )
        llm_stream3 = ag_llm.chat(chat_ctx=ctx3)

        async def consume_then_interrupt():
            async for _ in llm_stream3:
                pass

        task = asyncio.create_task(consume_then_interrupt())
        await asyncio.sleep(1.5)
        await llm_stream3.aclose()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        rss_after_mb = proc.memory_info().rss / (1024 * 1024)
        print(
            f"\n[RESOURCE METRICS] RSS before: {rss_before_mb:.1f} MB | "
            f"RSS after (Whisper base + Piper + Silero + ACP): {rss_after_mb:.1f} MB | "
            f"Transcribed: {transcribed_prompt!r} | Reply1: {reply1!r}"
        )
    finally:
        await bridge.stop()
