"""Unit tests for FastAPI backend auth, LiveKit tokens, bridge status, and approvals."""

import jwt
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import BackendSettings
from pc_bridge.acp_client import pick_runtime_option_id


TEST_CLIENT_TOKEN = "test-client-secret-minimum-32-chars-ok"
TEST_BRIDGE_SECRET = "test-bridge-secret-minimum-32-chars-ok"


def _make_settings(*, allow_remote_prompt: bool = False) -> BackendSettings:
    return BackendSettings(
        rp_client_bearer_token=TEST_CLIENT_TOKEN,
        rp_bridge_secret=TEST_BRIDGE_SECRET,
        rp_allow_remote_prompt=allow_remote_prompt,
        livekit_url="wss://test.livekit.cloud",
        livekit_api_key="lk_test_key",
        livekit_api_secret="lk_test_secret_at_least_32_characters_long",
    )


def _auth_headers(token: str = TEST_CLIENT_TOKEN) -> dict[str, str]:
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
        "/ws/bridge", headers={"x-bridge-secret": TEST_BRIDGE_SECRET}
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


def test_config_validator_rejects_insecure_defaults_and_short_secrets():
    import pytest
    from pydantic import ValidationError

    # Old default client token with "change-me"
    with pytest.raises(ValidationError):
        BackendSettings(
            rp_client_bearer_token="dev-client-token-change-me",
            rp_bridge_secret=TEST_BRIDGE_SECRET,
            livekit_api_secret="lk_test_secret_at_least_32_characters_long",
        )

    # Old default bridge secret with "change-me"
    with pytest.raises(ValidationError):
        BackendSettings(
            rp_client_bearer_token=TEST_CLIENT_TOKEN,
            rp_bridge_secret="dev-bridge-secret-change-me",
            livekit_api_secret="lk_test_secret_at_least_32_characters_long",
        )

    # Old default livekit_api_secret starting with "devsecret-"
    with pytest.raises(ValidationError):
        BackendSettings(
            rp_client_bearer_token=TEST_CLIENT_TOKEN,
            rp_bridge_secret=TEST_BRIDGE_SECRET,
            livekit_api_secret="devsecret-minimum-32-chars-for-hs256",
        )

    # Short secrets (< 32 chars)
    with pytest.raises(ValidationError):
        BackendSettings(
            rp_client_bearer_token="short",
            rp_bridge_secret=TEST_BRIDGE_SECRET,
            livekit_api_secret="lk_test_secret_at_least_32_characters_long",
        )


def test_acp_prompt_disabled_by_default_and_client_auth_only():
    app = create_app(_make_settings(allow_remote_prompt=False))
    client = TestClient(app)

    # Default rp_allow_remote_prompt=False returns 403 for authenticated client
    res = client.post("/api/acp/prompt", headers=_auth_headers(), json={"text": "hi"})
    assert res.status_code == 403

    # Bridge secret alone is rejected (require_client_auth only)
    res_bridge = client.post(
        "/api/acp/prompt",
        headers={"x-bridge-secret": TEST_BRIDGE_SECRET},
        json={"text": "hi"},
    )
    assert res_bridge.status_code == 401


def test_ws_rejects_query_token_and_survives_malformed_bridge_messages():
    import pytest
    from starlette.websockets import WebSocketDisconnect

    app = create_app(_make_settings())
    client = TestClient(app)
    client.post("/api/devices/register", headers=_auth_headers(), json={"device_id": "pixel-8"})

    # ?token= query param without header must be rejected on both /ws/client and /ws/bridge
    with pytest.raises(WebSocketDisconnect) as exc_c:
        with client.websocket_connect(f"/ws/client?token={TEST_CLIENT_TOKEN}&device_id=pixel-8"):
            pass
    assert exc_c.value.code == 4401

    with pytest.raises(WebSocketDisconnect) as exc_b:
        with client.websocket_connect(f"/ws/bridge?token={TEST_BRIDGE_SECRET}"):
            pass
    assert exc_b.value.code == 4401

    # /ws/bridge survives malformed JSON and missing approval_id without dropping
    with client.websocket_connect(
        "/ws/bridge", headers={"x-bridge-secret": TEST_BRIDGE_SECRET}
    ) as ws:
        ws.send_json({
            "type": "register",
            "bridge_id": "win-pc",
            "antigravity_ready": True,
            "allowed_workspaces": [r"D:\RP\RP test project\rp call\poc\disposable_ws"],
            "default_workspace": r"D:\RP\RP test project\rp call\poc\disposable_ws",
        })
        assert ws.receive_json()["type"] == "registered"

        ws.send_text("{not-valid-json")
        ws.send_json({"type": "approval_request", "call_id": "standalone"})
        ws.send_json({"type": "heartbeat", "antigravity_ready": True})
        assert ws.receive_json()["type"] == "heartbeat_ack"


def test_join_call_rejects_terminal_statuses_and_unregistered_device():
    from backend.models import CallStatus

    app = create_app(_make_settings())
    client = TestClient(app)

    with client.websocket_connect(
        "/ws/bridge", headers={"x-bridge-secret": TEST_BRIDGE_SECRET}
    ) as ws:
        ws.send_json({
            "type": "register",
            "bridge_id": "win-pc",
            "antigravity_ready": True,
            "allowed_workspaces": [r"D:\RP\RP test project\rp call\poc\disposable_ws"],
            "default_workspace": r"D:\RP\RP test project\rp call\poc\disposable_ws",
        })
        assert ws.receive_json()["type"] == "registered"
        client.post("/api/devices/register", headers=_auth_headers(), json={"device_id": "pixel-8"})
        start = client.post("/api/calls/start", headers=_auth_headers(), json={"device_id": "pixel-8"})
        call_id = start.json()["call_id"]

        # Unregistered device_id rejected with 403
        unreg = client.get(
            f"/api/calls/{call_id}/join?device_id=unknown-dev",
            headers=_auth_headers(),
        )
        assert unreg.status_code == 403

        # Terminal statuses rejected with 409
        for st in (CallStatus.ENDED, CallStatus.EXPIRED, CallStatus.FAILED, CallStatus.REJECTED):
            app.state.store.calls[call_id].status = st
            res = client.get(
                f"/api/calls/{call_id}/join?device_id=pixel-8",
                headers=_auth_headers(),
            )
            assert res.status_code == 409


def test_auth_failure_rate_limit_returns_429():
    app = create_app(_make_settings())
    client = TestClient(app)

    for _ in range(10):
        r = client.get("/api/bridge/status", headers={"Authorization": "Bearer bad-token"})
        assert r.status_code == 401

    limited = client.get("/api/bridge/status", headers={"Authorization": "Bearer bad-token"})
    assert limited.status_code == 429
