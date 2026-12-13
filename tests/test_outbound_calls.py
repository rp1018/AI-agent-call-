"""Tests for Antigravity -> Android outbound calling, FCM, answer, decline, expiry, and dedupe."""

from datetime import timedelta

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import BackendSettings
from backend.models import CallSession
from backend.state import utcnow


class FakeFcmSender:
    def __init__(self, configured: bool = True):
        self._configured = configured
        self.sent: list[tuple[str, CallSession]] = []

    @property
    def is_configured(self) -> bool:
        return self._configured

    async def send_incoming_call(self, fcm_token: str, session: CallSession) -> str:
        self.sent.append((fcm_token, session))
        return "msg-id-1"


def _settings(ttl_s: int = 45) -> BackendSettings:
    return BackendSettings(
        rp_client_bearer_token="client-tok-minimum-32-chars-for-test",
        rp_bridge_secret="bridge-sec-minimum-32-chars-for-test",
        livekit_url="wss://test.livekit.cloud",
        livekit_api_key="lk_key",
        livekit_api_secret="lk_secret_at_least_32_characters_long",
        outbound_call_ttl_seconds=ttl_s,
    )


def _client_headers() -> dict[str, str]:
    return {
        "Authorization": "Bearer client-tok-minimum-32-chars-for-test",
        "X-User-Id": "u1",
        "X-Device-Id": "android-1",
    }


def test_outbound_call_requires_auth_and_fcm_config():
    app = create_app(_settings(), fcm_sender=FakeFcmSender(configured=False))
    client = TestClient(app)

    assert client.post("/api/calls/outbound", json={"reason": "hi"}).status_code == 401

    with client.websocket_connect("/ws/bridge", headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"}) as ws:
        ws.send_json({
            "type": "register",
            "bridge_id": "win-pc",
            "antigravity_ready": True,
            "allowed_workspaces": [r"D:\RP\RP test project\rp call\poc\disposable_ws"],
            "default_workspace": r"D:\RP\RP test project\rp call\poc\disposable_ws",
        })
        assert ws.receive_json()["type"] == "registered"

        client.post(
            "/api/devices/register",
            headers=_client_headers(),
            json={"device_id": "android-1", "fcm_token": "fcm-tok-1"},
        )

        res = client.post(
            "/api/calls/outbound",
            headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"},
            json={"reason": "Build finished"},
        )
        assert res.status_code == 503
        assert "firebase" in res.json()["detail"].lower()


def test_outbound_call_answer_dedupe_and_decline():
    fcm = FakeFcmSender(configured=True)
    app = create_app(_settings(), fcm_sender=fcm)
    client = TestClient(app)

    with client.websocket_connect("/ws/bridge", headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"}) as ws:
        ws.send_json({
            "type": "register",
            "bridge_id": "win-pc",
            "antigravity_ready": True,
            "allowed_workspaces": [r"D:\RP\RP test project\rp call\poc\disposable_ws"],
            "default_workspace": r"D:\RP\RP test project\rp call\poc\disposable_ws",
        })
        assert ws.receive_json()["type"] == "registered"

        client.post(
            "/api/devices/register",
            headers=_client_headers(),
            json={"device_id": "android-1", "fcm_token": "fcm-tok-1"},
        )

        # 1. PC Bridge initiates outbound call
        out1 = client.post(
            "/api/calls/outbound",
            headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"},
            json={"reason": "Tests failed"},
        )
        assert out1.status_code == 200
        call_id = out1.json()["call_id"]
        assert out1.json()["status"] == "ringing"
        assert len(fcm.sent) == 1
        assert fcm.sent[0][0] == "fcm-tok-1"

        # 2. Duplicate outbound call while ringing -> 409
        dup = client.post(
            "/api/calls/outbound",
            headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"},
            json={"reason": "Again"},
        )
        assert dup.status_code == 409

        # 3. Android accepts -> returns LiveKit JoinCallResponse and starts PC session
        ans = client.post(
            f"/api/calls/{call_id}/answer",
            headers=_client_headers(),
            json={"device_id": "android-1"},
        )
        assert ans.status_code == 200
        assert ans.json()["access_token"]
        start_msg = ws.receive_json()
        assert start_msg["type"] == "start_session"
        assert start_msg["call_id"] == call_id

        # End call 1
        client.post(f"/api/calls/{call_id}/end", headers=_client_headers(), json={"reason": "done"})
        assert ws.receive_json()["type"] == "end_session"

        # 4. Outbound call 2 -> Android declines -> notifies PC bridge
        out2 = client.post(
            "/api/calls/outbound",
            headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"},
            json={"reason": "Ready to review"},
        )
        assert out2.status_code == 200
        call2_id = out2.json()["call_id"]

        dec = client.post(
            f"/api/calls/{call2_id}/decline",
            headers=_client_headers(),
            json={"device_id": "android-1", "reason": "busy"},
        )
        assert dec.status_code == 200
        assert dec.json()["status"] == "rejected"
        declined_msg = ws.receive_json()
        assert declined_msg["type"] == "outbound_call_declined"
        assert declined_msg["call_id"] == call2_id


def test_outbound_call_expired_returns_410():
    fcm = FakeFcmSender(configured=True)
    app = create_app(_settings(ttl_s=45), fcm_sender=fcm)
    client = TestClient(app)

    with client.websocket_connect("/ws/bridge", headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"}) as ws:
        ws.send_json({
            "type": "register",
            "bridge_id": "win-pc",
            "antigravity_ready": True,
            "allowed_workspaces": [r"D:\RP\RP test project\rp call\poc\disposable_ws"],
            "default_workspace": r"D:\RP\RP test project\rp call\poc\disposable_ws",
        })
        assert ws.receive_json()["type"] == "registered"
        client.post(
            "/api/devices/register",
            headers=_client_headers(),
            json={"device_id": "android-1", "fcm_token": "fcm-tok-1"},
        )

        out = client.post(
            "/api/calls/outbound",
            headers={"x-bridge-secret": "bridge-sec-minimum-32-chars-for-test"},
            json={"reason": "Timeout check"},
        )
        call_id = out.json()["call_id"]
        app.state.store.calls[call_id].expires_at = utcnow() - timedelta(seconds=5)

        ans = client.post(
            f"/api/calls/{call_id}/answer",
            headers=_client_headers(),
            json={"device_id": "android-1"},
        )
        assert ans.status_code == 410
