"""Real end-to-end integration test: FastAPI Backend <-> PC Bridge <-> real `agy acp --stdio`."""

import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

from backend.app import create_app
from backend.config import BackendSettings
from pc_bridge.bridge import PcBridgeService
from pc_bridge.config import BridgeSettings

DISPOSABLE_WS = Path(r"D:\RP\RP test project\rp call\poc\disposable_ws")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.asyncio
async def test_full_bridge_and_real_antigravity_acp_lifecycle(tmp_path: Path):
    port = _free_port()
    client_token = "e2e-client-token-minimum-32-chars-ok"
    bridge_secret = "e2e-bridge-secret-minimum-32-chars-ok"

    backend_cfg = BackendSettings(
        rp_backend_host="127.0.0.1",
        rp_backend_port=port,
        rp_client_bearer_token=client_token,
        rp_bridge_secret=bridge_secret,
        livekit_url="wss://test.livekit.cloud",
        livekit_api_key="lk_e2e_key",
        livekit_api_secret="lk_e2e_secret_at_least_32_characters_long",
    )
    app = create_app(backend_cfg)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    base_url = f"http://127.0.0.1:{port}"
    headers = {
        "Authorization": f"Bearer {client_token}",
        "X-User-Id": "e2e-user",
        "X-Device-Id": "e2e-android",
    }

    # Wait for uvicorn to bind
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as http:
        for _ in range(30):
            try:
                r = await http.get("/health")
                if r.status_code == 200:
                    break
            except Exception:
                pass
            await asyncio.sleep(0.1)

        audit_dir = tmp_path / "audit_logs"
        bridge_cfg = BridgeSettings(
            rp_bridge_id="e2e-win-pc",
            rp_bridge_secret=bridge_secret,
            rp_bridge_backend_ws_url=f"ws://127.0.0.1:{port}/ws/bridge",
            rp_allowed_workspaces=str(DISPOSABLE_WS),
            rp_default_workspace=str(DISPOSABLE_WS),
            rp_approval_timeout_seconds=60,
            rp_heartbeat_interval_seconds=2,
            rp_audit_log_dir=str(audit_dir),
            rp_acp_log_path=str(tmp_path / "acp_e2e.log"),
        )
        bridge = PcBridgeService(bridge_cfg)
        bridge_task = asyncio.create_task(bridge.run_forever())

        # Clean any leftover test files
        approved_file = DISPOSABLE_WS / "e2e_approved.txt"
        rejected_file = DISPOSABLE_WS / "e2e_rejected.txt"
        for f in (approved_file, rejected_file):
            if f.exists():
                f.unlink()

        try:
            # 1. Wait for bridge registration and standby ACP readiness
            for _ in range(150):
                h = (await http.get("/health")).json()
                if h["bridge_online"] and h["antigravity_ready"]:
                    break
                await asyncio.sleep(0.2)
            h_ready = (await http.get("/health")).json()
            assert h_ready["bridge_online"] is True
            assert h_ready["antigravity_ready"] is True

            # 2. Register device and start call
            reg_res = await http.post(
                "/api/devices/register",
                headers=headers,
                json={"device_id": "e2e-android"},
            )
            assert reg_res.status_code == 200

            start_res = await http.post(
                "/api/calls/start",
                headers=headers,
                json={"device_id": "e2e-android"},
            )
            assert start_res.status_code == 200
            call_id = start_res.json()["call_id"]

            # Wait for ACP session_ready
            for _ in range(100):
                c = (await http.get(f"/api/calls/{call_id}", headers=headers)).json()
                if c["status"] == "active" and c["acp_session_id"]:
                    break
                await asyncio.sleep(0.2)
            call_data = (await http.get(f"/api/calls/{call_id}", headers=headers)).json()
            assert call_data["status"] == "active"

            async def wait_for_prompt_result(prev_len: int, timeout_s: float = 90.0) -> dict:
                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    evts = (await http.get(f"/api/calls/{call_id}/events", headers=headers)).json()
                    for e in evts[prev_len:]:
                        if e.get("type") == "prompt_result":
                            return e
                    await asyncio.sleep(0.25)
                raise TimeoutError("Timed out waiting for prompt_result")

            # 3. Turn 1: Read tool + memory + streaming updates
            evts_before = len((await http.get(f"/api/calls/{call_id}/events", headers=headers)).json())
            p1 = await http.post(
                f"/api/calls/{call_id}/prompt",
                headers=headers,
                json={"text": "Read sample.txt in this workspace and remember code GAMMA-303. Reply in 1 short sentence."},
            )
            assert p1.status_code == 200
            res1 = await wait_for_prompt_result(evts_before)
            assert res1["result"]["stopReason"] == "end_turn"

            # 4. Turn 2: Permission APPROVE -> creates e2e_approved.txt
            evts_before = len((await http.get(f"/api/calls/{call_id}/events", headers=headers)).json())
            await http.post(
                f"/api/calls/{call_id}/prompt",
                headers=headers,
                json={"text": "Create a file named e2e_approved.txt containing only 'APPROVED_OK'. Keep reply under 1 sentence."},
            )
            # Wait for pending approval and approve it
            approved_id = None
            for _ in range(120):
                apprs = (await http.get(f"/api/calls/{call_id}/approvals", headers=headers)).json()
                pending = [a for a in apprs if a["status"] == "pending"]
                if pending:
                    approved_id = pending[0]["approval_id"]
                    dec = await http.post(
                        f"/api/approvals/{approved_id}/decide",
                        headers=headers,
                        json={"decision": "approve"},
                    )
                    assert dec.status_code == 200
                    break
                await asyncio.sleep(0.25)
            assert approved_id is not None
            res2 = await wait_for_prompt_result(evts_before)
            assert res2["result"]["stopReason"] == "end_turn"
            assert approved_file.exists()

            # 5. Turn 3: Permission REJECT -> does NOT create e2e_rejected.txt
            evts_before = len((await http.get(f"/api/calls/{call_id}/events", headers=headers)).json())
            await http.post(
                f"/api/calls/{call_id}/prompt",
                headers=headers,
                json={"text": "Create a file named e2e_rejected.txt containing only 'NOPE'. Keep reply under 1 sentence."},
            )
            rejected_id = None
            for _ in range(120):
                apprs = (await http.get(f"/api/calls/{call_id}/approvals", headers=headers)).json()
                pending = [a for a in apprs if a["status"] == "pending"]
                if pending:
                    rejected_id = pending[0]["approval_id"]
                    dec = await http.post(
                        f"/api/approvals/{rejected_id}/decide",
                        headers=headers,
                        json={"decision": "reject"},
                    )
                    assert dec.status_code == 200
                    break
                await asyncio.sleep(0.25)
            assert rejected_id is not None
            res3 = await wait_for_prompt_result(evts_before)
            assert res3["result"]["stopReason"] == "end_turn"
            assert not rejected_file.exists()

            # 6. Turn 4: Multi-turn continuity
            evts_before = len((await http.get(f"/api/calls/{call_id}/events", headers=headers)).json())
            await http.post(
                f"/api/calls/{call_id}/prompt",
                headers=headers,
                json={"text": "What was the secret code I asked you to remember?"},
            )
            res4 = await wait_for_prompt_result(evts_before)
            assert res4["result"]["stopReason"] == "end_turn"
            evts = (await http.get(f"/api/calls/{call_id}/events", headers=headers)).json()
            turn4_text = "".join(
                e.get("update", {}).get("content", {}).get("text", "")
                for e in evts[evts_before:]
                if e.get("type") == "agent_update"
                and e.get("update", {}).get("sessionUpdate") == "agent_message_chunk"
            )
            assert "GAMMA-303" in turn4_text

            # 7. Turn 5: Task cancellation
            evts_before = len(evts)
            await http.post(
                f"/api/calls/{call_id}/prompt",
                headers=headers,
                json={"text": "Write a detailed 500-word explanation of TCP congestion control."},
            )
            await asyncio.sleep(1.5)
            cancel_res = await http.post(f"/api/calls/{call_id}/cancel", headers=headers)
            assert cancel_res.status_code == 200
            res5 = await wait_for_prompt_result(evts_before)
            assert res5["result"]["stopReason"] == "cancelled"

            # 8. End call
            end_res = await http.post(
                f"/api/calls/{call_id}/end",
                headers=headers,
                json={"reason": "e2e_complete"},
            )
            assert end_res.status_code == 200
            assert end_res.json()["status"] == "ended"

            # 9. Verify disconnect & automatic reconnect recovery
            assert bridge._ws is not None
            await bridge._ws.close()
            await asyncio.sleep(0.5)
            for _ in range(50):
                h = (await http.get("/health")).json()
                if h["bridge_online"]:
                    break
                await asyncio.sleep(0.2)
            assert (await http.get("/health")).json()["bridge_online"] is True

            # 10. Verify audit log
            audit_lines = (audit_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()
            event_types = {json.loads(line)["event_type"] for line in audit_lines}
            assert {
                "bridge_connected",
                "session_started",
                "prompt_received",
                "approval_requested",
                "approval_decided",
                "task_cancelled",
                "session_ended",
            }.issubset(event_types)
        finally:
            for f in (approved_file, rejected_file):
                if f.exists():
                    f.unlink()
            await bridge.stop()
            bridge_task.cancel()
            try:
                await bridge_task
            except asyncio.CancelledError:
                pass
            server.should_exit = True
            server_thread.join(timeout=5)
