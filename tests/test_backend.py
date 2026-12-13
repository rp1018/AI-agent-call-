"""Unit tests for FastAPI backend auth, LiveKit tokens, bridge status, and approvals."""

import jwt
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import BackendSettings
from pc_bridge.acp_client import pick_runtime_option_id


def _make_settings() -> BackendSettings:
    return BackendSettings(
        rp_client_bearer_token="test-client-secret",
        rp_bridge_secret="test-bridge-secret",
        livekit_url="wss://test.livekit.cloud",
        livekit_api_key="lk_test_key",
        livekit_api_secret="lk_test_secret_at_least_32_characters_long",
    )


def _auth_headers(token: str = "test-client-secret") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-User-Id": "user-1",
        "X-Device-Id": "pixel-8",
    }


def test_unauthorized_requests_rejected():
    app = create_app(_make_settings())
    client = TestClient(app)

    assert client.post("/api/devices/register", json={"device_id": "d1"}).status_code == 401
    assert client.post(
        "/api/devices/register",
        headers=_auth_headers("wrong-token"),
        json={"device_id": "d1"},
    ).status_code == 401
    assert client.get("/api/bridge/status").status_code == 401


def test_device_registration_and_pc_offline():
    app = create_app(_make_settings())
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["bridge_online"] is False

    reg = client.post(
        "/api/devices/register",
        headers=_auth_headers(),
        json={"device_id": "pixel-8", "device_name": "Pixel 8"},
    )
    assert reg.status_code == 200
    assert reg.json()["device_id"] == "pixel-8"

    start = client.post(
        "/api/calls/start",
        headers=_auth_headers(),
        json={"device_id": "pixel-8"},
    )
    assert start.status_code == 503
    assert "offline" in start.json()["detail"].lower()


def test_bridge_ws_auth_heartbeat_livekit_jwt_and_approval_dedupe():
    settings = _make_settings()
    app = create_app(settings)
    client = TestClient(app)

    # Unauthorized WS must fail
    try:
        with client.websocket_connect("/ws/bridge", headers={"x-bridge-secret": "bad"}):
            assert False, "Expected unauthorized websocket to be rejected"
    except Exception:
        pass

    with client.websocket_connect(
        "/ws/bridge", headers={"x-bridge-secret": "test-bridge-secret"}
    ) as ws:
        ws.send_json({
            "type": "register",
            "bridge_id": "win-pc-1",
            "antigravity_ready": True,
            "allowed_workspaces": [r"D:\RP\RP test project\rp call\poc\disposable_ws"],
            "default_workspace": r"D:\RP\RP test project\rp call\poc\disposable_ws",
        })
        assert ws.receive_json()["type"] == "registered"

        ws.send_json({"type": "heartbeat", "bridge_id": "win-pc-1", "antigravity_ready": True})
        assert ws.receive_json()["type"] == "heartbeat_ack"

        registered = client.post(
            "/api/devices/register",
            headers=_auth_headers(),
            json={"device_id": "pixel-8", "device_name": "Pixel 8"},
        )
        assert registered.status_code == 200

        # Start call & verify LiveKit JWT
        start = client.post(
            "/api/calls/start",
            headers=_auth_headers(),
            json={"device_id": "pixel-8"},
        )
        assert start.status_code == 200
        join_data = start.json()
        assert join_data["bridge_online"] is True
        decoded = jwt.decode(
            join_data["access_token"],
            settings.livekit_api_secret,
            algorithms=["HS256"],
        )
        assert decoded["iss"] == settings.livekit_api_key
        assert decoded["video"]["room"] == join_data["room_name"]
        assert decoded["video"]["roomJoin"] is True

        # Consume start_session on bridge WS
        start_msg = ws.receive_json()
        assert start_msg["type"] == "start_session"
        call_id = start_msg["call_id"]

        # Simulate approval_request with non-hardcoded runtime option IDs
        ws.send_json({
            "type": "approval_request",
            "approval_id": "appr-1",
            "call_id": call_id,
            "tool_name": "write_file",
            "title": "Write test.txt",
            "kind": "edit",
            "locations": [],
            "raw_input": {},
            "options": [
                {"optionId": "runtime_allow_xyz", "name": "Allow Once", "kind": "allow_once"},
                {"optionId": "runtime_deny_abc", "name": "Reject Once", "kind": "reject_once"},
            ],
        })

        # Approve once
        dec1 = client.post(
            "/api/approvals/appr-1/decide",
            headers=_auth_headers(),
            json={"decision": "approve"},
        )
        assert dec1.status_code == 200
        assert dec1.json()["selected_option_id"] == "runtime_allow_xyz"
        assert dec1.json()["status"] == "approved"

        # Duplicate approval must be rejected with 409 Conflict
        dec2 = client.post(
            "/api/approvals/appr-1/decide",
            headers=_auth_headers(),
            json={"decision": "approve"},
        )
        assert dec2.status_code == 409

        decision_msg = ws.receive_json()
        assert decision_msg["type"] == "approval_decision"
        assert decision_msg["option_id"] == "runtime_allow_xyz"


def test_runtime_option_id_picker():
    options = [
        {"optionId": "custom-allow-id", "name": "Allow", "kind": "allow_once"},
        {"optionId": "custom-reject-id", "name": "Reject", "kind": "reject_once"},
    ]
    assert pick_runtime_option_id(options, "approve") == "custom-allow-id"
    assert pick_runtime_option_id(options, "reject") == "custom-reject-id"
