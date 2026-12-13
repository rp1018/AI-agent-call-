"""Phase 6 integration matrix & performance measurements (local real ACP/Backend/Voice)."""

import asyncio
import json
import os
import socket
import threading
import time
from pathlib import Path

import httpx
import psutil
import pytest
import uvicorn
from livekit import rtc
from livekit.agents import APIConnectOptions

from backend.app import create_app
from backend.config import BackendSettings
from pc_bridge.bridge import PcBridgeService
from pc_bridge.config import BridgeSettings
from voice_agent.config import VoiceAgentSettings
from voice_agent.stt_whisper import FasterWhisperSTT
from voice_agent.tts_piper import PiperTTS

DISPOSABLE_WS = Path(r"D:\RP\RP test project\rp call\poc\disposable_ws")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.asyncio
async def test_antigravity_unavailable_returns_503():
    from fastapi.testclient import TestClient

    tok = "p6-tok-minimum-32-characters-long-ok"
    bsec = "p6-bsec-minimum-32-characters-long-ok"
    settings = BackendSettings(
        rp_client_bearer_token=tok,
        rp_bridge_secret=bsec,
        livekit_api_secret="lk_p6_secret_at_least_32_characters_long",
    )
    app = create_app(settings)
    client = TestClient(app)

    with client.websocket_connect("/ws/bridge", headers={"x-bridge-secret": bsec}) as ws:
        ws.send_json({
            "type": "register",
            "bridge_id": "win-pc",
            "antigravity_ready": False,
            "allowed_workspaces": [str(DISPOSABLE_WS)],
            "default_workspace": str(DISPOSABLE_WS),
        })
        assert ws.receive_json()["type"] == "registered"

        client.post(
            "/api/devices/register",
            headers={"Authorization": f"Bearer {tok}", "X-Device-Id": "android-1"},
            json={"device_id": "android-1"},
        )

        res = client.post(
            "/api/calls/start",
            headers={"Authorization": f"Bearer {tok}", "X-Device-Id": "android-1"},
            json={"device_id": "android-1"},
        )
        assert res.status_code == 503
        assert "unavailable" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_repeated_calls_tool_failure_cleanup_and_perf(tmp_path: Path):
    port = _free_port()
    p6_tok = "p6-tok-minimum-32-characters-long-ok"
    p6_bsec = "p6-bsec-minimum-32-characters-long-ok"
    backend_cfg = BackendSettings(
        rp_backend_host="127.0.0.1",
        rp_backend_port=port,
        rp_client_bearer_token=p6_tok,
        rp_bridge_secret=p6_bsec,
        livekit_url="wss://test.livekit.cloud",
        livekit_api_key="lk_p6_key",
        livekit_api_secret="lk_p6_secret_at_least_32_characters_long",
    )
    app = create_app(backend_cfg)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    headers = {"Authorization": f"Bearer {p6_tok}", "X-User-Id": "u1", "X-Device-Id": "d1"}
    bridge_cfg = BridgeSettings(
        rp_bridge_id="p6-bridge",
        rp_bridge_secret=p6_bsec,
        rp_bridge_backend_ws_url=f"ws://127.0.0.1:{port}/ws/bridge",
        rp_allowed_workspaces=str(DISPOSABLE_WS),
        rp_default_workspace=str(DISPOSABLE_WS),
        rp_enable_voice_agent=False,
        rp_audit_log_dir=str(tmp_path / "audit"),
        rp_acp_log_path=str(tmp_path / "acp_p6.log"),
    )
    bridge = PcBridgeService(bridge_cfg)
    bridge_task = asyncio.create_task(bridge.run_forever())

    vs = VoiceAgentSettings()
    tts_plugin = PiperTTS(model_path=vs.rp_piper_model_path, config_path=vs.rp_piper_config_path)
    stt_plugin = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")

    proc = psutil.Process(os.getpid())
    proc.cpu_percent(interval=None)

    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=20.0) as http:
            for _ in range(150):
                try:
                    h = (await http.get("/health")).json()
                    if h["bridge_online"] and h["antigravity_ready"]:
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.2)
            assert (await http.get("/health")).json()["antigravity_ready"] is True

            # Register device before starting calls
            reg = await http.post("/api/devices/register", headers=headers, json={"device_id": "d1"})
            assert reg.status_code == 200

            # Call 1: Start -> Tool failure on nonexistent file -> End
            c1 = (await http.post("/api/calls/start", headers=headers, json={"device_id": "d1"})).json()
            call1_id = c1["call_id"]
            for _ in range(100):
                st = (await http.get(f"/api/calls/{call1_id}", headers=headers)).json()
                if st["status"] == "active":
                    break
                await asyncio.sleep(0.2)

            ev_before = len((await http.get(f"/api/calls/{call1_id}/events", headers=headers)).json())
            t_acp_start = time.perf_counter()
            await http.post(
                f"/api/calls/{call1_id}/prompt",
                headers=headers,
                json={"text": "Read does_not_exist_12345.txt and report honestly if it fails. One sentence."},
            )
            first_chunk_ms = None
            res1 = None
            deadline = time.monotonic() + 90.0
            while time.monotonic() < deadline:
                evts = (await http.get(f"/api/calls/{call1_id}/events", headers=headers)).json()
                for e in evts[ev_before:]:
                    if first_chunk_ms is None and e.get("type") == "agent_update" and e.get("update", {}).get("sessionUpdate") == "agent_message_chunk":
                        first_chunk_ms = (time.perf_counter() - t_acp_start) * 1000.0
                    if e.get("type") == "prompt_result":
                        res1 = e
                        break
                if res1 is not None:
                    break
                await asyncio.sleep(0.2)
            assert res1 is not None
            assert res1["result"]["stopReason"] == "end_turn"

            await http.post(f"/api/calls/{call1_id}/end", headers=headers, json={"reason": "done_1"})
            await asyncio.sleep(0.5)
            assert call1_id not in bridge.sessions

            # Call 2: Repeated call attempt + STT/TTS latency measurement
            c2 = (await http.post("/api/calls/start", headers=headers, json={"device_id": "d1"})).json()
            call2_id = c2["call_id"]
            assert call2_id != call1_id
            for _ in range(100):
                st = (await http.get(f"/api/calls/{call2_id}", headers=headers)).json()
                if st["status"] == "active":
                    break
                await asyncio.sleep(0.2)
            assert call2_id in bridge.sessions

            t_tts = time.perf_counter()
            s_tts = tts_plugin.synthesize("Check project status.")
            pcm = bytearray()
            sr = 22050
            async for ev in s_tts:
                sr = ev.frame.sample_rate
                pcm.extend(ev.frame.data)
            await s_tts.aclose()
            tts_ms = (time.perf_counter() - t_tts) * 1000.0

            t_stt = time.perf_counter()
            frame = rtc.AudioFrame(
                data=bytes(pcm),
                sample_rate=sr,
                num_channels=1,
                samples_per_channel=len(pcm) // 2,
            )
            stt_ev = await stt_plugin._recognize_impl(frame, conn_options=APIConnectOptions())
            stt_ms = (time.perf_counter() - t_stt) * 1000.0
            assert len(stt_ev.alternatives[0].text) > 5

            await http.post(f"/api/calls/{call2_id}/end", headers=headers, json={"reason": "done_2"})
            await asyncio.sleep(0.5)
            assert [k for k in bridge.sessions if k != "standalone"] == []

            rss_mb = proc.memory_info().rss / (1024 * 1024)
            cpu_pct = proc.cpu_percent(interval=0.2)
            print(
                f"\n[PHASE 6 PERF] STT(base): {stt_ms:.0f} ms | "
                f"TTS(Piper): {tts_ms:.0f} ms | "
                f"ACP first-chunk: {first_chunk_ms or 0:.0f} ms | "
                f"RSS: {rss_mb:.1f} MB | CPU: {cpu_pct:.1f}%"
            )
    finally:
        await bridge.stop()
        bridge_task.cancel()
        try:
            await bridge_task
        except asyncio.CancelledError:
            pass
        server.should_exit = True
        thread.join(timeout=5)
