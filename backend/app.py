"""FastAPI application for RP CALL backend."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status

from .auth import require_bridge_or_client_auth, require_client_auth, verify_bridge_token
from .config import BackendSettings, get_settings
from .fcm_service import FcmSender, FirebaseFcmService
from .livekit_tokens import create_livekit_token
from .models import (
    ApprovalDecisionRequest,
    ApprovalRequestRecord,
    ApprovalStatus,
    BridgeStatusRecord,
    CallSession,
    CallStatus,
    DeclineCallRequest,
    DeviceRecord,
    DeviceRegisterRequest,
    EndCallRequest,
    HealthResponse,
    JoinCallResponse,
    OutboundCallRequest,
    PromptRequest,
    StartCallRequest,
)
from .state import BackendState, utcnow


def create_app(
    settings: BackendSettings | None = None,
    fcm_sender: FcmSender | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    fcm = fcm_sender or FirebaseFcmService(cfg.firebase_credentials_path)
    state = BackendState(
        heartbeat_ttl_seconds=cfg.bridge_heartbeat_ttl_seconds,
        approval_ttl_seconds=cfg.approval_ttl_seconds,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield

    app = FastAPI(
        title="RP CALL Backend",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.store = state

    # Override dependency when custom settings are passed (useful in tests)
    def _get_cfg() -> BackendSettings:
        return cfg

    app.dependency_overrides[get_settings] = _get_cfg

    async def _send_to_bridge(bridge_id: str, payload: dict[str, Any]):
        ws = state.bridge_sockets.get(bridge_id)
        if not ws or not state.is_bridge_online(bridge_id):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="PC bridge is offline.",
            )
        try:
            await ws.send_text(json.dumps(payload))
        except Exception as exc:
            state.mark_bridge_offline(bridge_id, ws)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to reach PC bridge: {exc}",
            ) from exc

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        primary = state.get_primary_online_bridge()
        active = sum(
            1
            for c in state.calls.values()
            if c.status in (CallStatus.RINGING, CallStatus.ANSWERED, CallStatus.CONNECTING, CallStatus.ACTIVE)
        )
        return HealthResponse(
            status="ok",
            bridge_online=primary is not None,
            antigravity_ready=bool(primary and primary.antigravity_ready),
            fcm_configured=fcm.is_configured,
            active_calls=active,
        )

    @app.post("/api/devices/register", response_model=DeviceRecord)
    async def register_device(
        req: DeviceRegisterRequest,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> DeviceRecord:
        return state.register_device(auth["user_id"], req)

    @app.get("/api/bridge/status", response_model=list[BridgeStatusRecord])
    async def bridge_status(
        _: dict[str, str] = Depends(require_client_auth),
    ) -> list[BridgeStatusRecord]:
        result: list[BridgeStatusRecord] = []
        for bid, rec in state.bridges.items():
            copy = rec.model_copy()
            copy.online = state.is_bridge_online(bid)
            result.append(copy)
        return result

    @app.post("/api/calls/start", response_model=JoinCallResponse)
    async def start_call(
        req: StartCallRequest,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> JoinCallResponse:
        bridge = state.get_primary_online_bridge(req.bridge_id)
        if not bridge:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Windows PC bridge is offline.",
            )
        if not bridge.antigravity_ready:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Antigravity agent is unavailable on the PC bridge.",
            )

        workspace = req.workspace or bridge.default_workspace
        session = state.create_call(
            user_id=auth["user_id"],
            device_id=req.device_id,
            bridge_id=bridge.bridge_id,
            workspace=workspace,
        )

        agent_token = create_livekit_token(
            api_key=cfg.livekit_api_key,
            api_secret=cfg.livekit_api_secret,
            identity=f"antigravity-{session.call_id[:8]}",
            room_name=session.room_name,
            name="Antigravity Agent",
            ttl_seconds=cfg.livekit_token_ttl_seconds,
        )

        await _send_to_bridge(
            bridge.bridge_id,
            {
                "type": "start_session",
                "call_id": session.call_id,
                "room_name": session.room_name,
                "workspace": workspace,
                "livekit_url": cfg.livekit_url,
                "agent_token": agent_token,
            },
        )

        identity = f"android-{req.device_id}"
        token = create_livekit_token(
            api_key=cfg.livekit_api_key,
            api_secret=cfg.livekit_api_secret,
            identity=identity,
            room_name=session.room_name,
            name=f"RP Call ({req.device_id})",
            ttl_seconds=cfg.livekit_token_ttl_seconds,
        )
        return JoinCallResponse(
            call_id=session.call_id,
            room_name=session.room_name,
            livekit_url=cfg.livekit_url,
            access_token=token,
            participant_identity=identity,
            bridge_online=True,
        )

    @app.post("/api/calls/outbound", response_model=CallSession)
    async def request_outbound_call(
        req: OutboundCallRequest,
        _: dict[str, str] = Depends(require_bridge_or_client_auth),
    ) -> CallSession:
        bridge = state.get_primary_online_bridge(req.bridge_id)
        if not bridge:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Windows PC bridge is offline.",
            )
        if not bridge.antigravity_ready:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Antigravity agent is unavailable on the PC bridge.",
            )

        device = state.get_target_device(req.device_id)
        if not device or not device.fcm_token:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No registered Android device with an FCM token.",
            )
        if not fcm.is_configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Firebase Admin credentials (FIREBASE_CREDENTIALS_PATH) are not configured on backend.",
            )
        if state.has_active_or_ringing_call(device.device_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Device already has an active or ringing call.",
            )

        workspace = req.workspace or bridge.default_workspace
        expires_at = utcnow() + timedelta(seconds=cfg.outbound_call_ttl_seconds)
        session = state.create_call(
            user_id=device.user_id,
            device_id=device.device_id,
            bridge_id=bridge.bridge_id,
            workspace=workspace,
            status=CallStatus.RINGING,
            caller_name=req.caller_name,
            reason=req.reason,
            expires_at=expires_at,
        )

        try:
            await fcm.send_incoming_call(device.fcm_token, session)
        except Exception as exc:
            session.status = CallStatus.FAILED
            session.ended_at = utcnow()
            session.end_reason = f"fcm_failed: {exc}"
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to deliver FCM push: {exc}",
            ) from exc

        return session

    @app.post("/api/calls/{call_id}/answer", response_model=JoinCallResponse)
    async def answer_call(
        call_id: str,
        req: EndCallRequest | None = None,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> JoinCallResponse:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        now = utcnow()
        if session.status == CallStatus.RINGING and session.expires_at and now > session.expires_at:
            session.status = CallStatus.EXPIRED
            session.ended_at = now
            session.end_reason = "ring_timeout"
            raise HTTPException(status_code=410, detail="Incoming call expired.")
        if session.status != CallStatus.RINGING:
            raise HTTPException(
                status_code=409,
                detail=f"Call cannot be answered in status '{session.status.value}'.",
            )

        session.status = CallStatus.ANSWERED
        session.answered_at = now

        agent_token = create_livekit_token(
            api_key=cfg.livekit_api_key,
            api_secret=cfg.livekit_api_secret,
            identity=f"antigravity-{session.call_id[:8]}",
            room_name=session.room_name,
            name="Antigravity Agent",
            ttl_seconds=cfg.livekit_token_ttl_seconds,
        )

        await _send_to_bridge(
            session.bridge_id,
            {
                "type": "start_session",
                "call_id": session.call_id,
                "room_name": session.room_name,
                "workspace": session.workspace,
                "livekit_url": cfg.livekit_url,
                "agent_token": agent_token,
                "initial_greeting": f"Hello! Antigravity calling. {session.reason or 'How can I help?'}",
            },
        )

        device_id = (req.device_id if req and req.device_id else None) or auth["device_id"] or session.device_id
        identity = f"android-{device_id}"
        token = create_livekit_token(
            api_key=cfg.livekit_api_key,
            api_secret=cfg.livekit_api_secret,
            identity=identity,
            room_name=session.room_name,
            name=f"RP Call ({device_id})",
            ttl_seconds=cfg.livekit_token_ttl_seconds,
        )
        return JoinCallResponse(
            call_id=session.call_id,
            room_name=session.room_name,
            livekit_url=cfg.livekit_url,
            access_token=token,
            participant_identity=identity,
            bridge_online=True,
        )

    @app.post("/api/calls/{call_id}/decline", response_model=CallSession)
    async def decline_call(
        call_id: str,
        req: DeclineCallRequest,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> CallSession:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        if session.status in (CallStatus.RINGING, CallStatus.ANSWERED):
            session.status = CallStatus.REJECTED
            session.ended_at = utcnow()
            session.end_reason = req.reason
            if state.is_bridge_online(session.bridge_id):
                try:
                    await _send_to_bridge(
                        session.bridge_id,
                        {
                            "type": "outbound_call_declined",
                            "call_id": call_id,
                            "reason": req.reason,
                        },
                    )
                except HTTPException:
                    pass
        return session

    @app.get("/api/calls/{call_id}", response_model=CallSession)
    async def get_call(
        call_id: str,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> CallSession:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        return session

    @app.get("/api/calls/{call_id}/join", response_model=JoinCallResponse)
    async def join_call(
        call_id: str,
        device_id: str = "android-client",
        _: dict[str, str] = Depends(require_client_auth),
    ) -> JoinCallResponse:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        if session.status == CallStatus.ENDED:
            raise HTTPException(status_code=409, detail="Call session has already ended.")
        identity = f"android-{device_id}"
        token = create_livekit_token(
            api_key=cfg.livekit_api_key,
            api_secret=cfg.livekit_api_secret,
            identity=identity,
            room_name=session.room_name,
            ttl_seconds=cfg.livekit_token_ttl_seconds,
        )
        return JoinCallResponse(
            call_id=session.call_id,
            room_name=session.room_name,
            livekit_url=cfg.livekit_url,
            access_token=token,
            participant_identity=identity,
            bridge_online=state.is_bridge_online(session.bridge_id),
        )

    @app.post("/api/calls/{call_id}/prompt")
    async def send_prompt(
        call_id: str,
        req: PromptRequest,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> dict[str, str]:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        if session.status == CallStatus.ENDED:
            raise HTTPException(status_code=409, detail="Call session has ended.")
        await _send_to_bridge(
            session.bridge_id,
            {"type": "prompt", "call_id": call_id, "text": req.text},
        )
        return {"status": "queued", "call_id": call_id}

    @app.post("/api/calls/{call_id}/cancel")
    async def cancel_task(
        call_id: str,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> dict[str, str]:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        await _send_to_bridge(
            session.bridge_id,
            {"type": "cancel", "call_id": call_id},
        )
        return {"status": "cancel_sent", "call_id": call_id}

    @app.post("/api/calls/{call_id}/end", response_model=CallSession)
    async def end_call(
        call_id: str,
        req: EndCallRequest,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> CallSession:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        if session.status != CallStatus.ENDED:
            session.status = CallStatus.ENDED
            session.ended_at = utcnow()
            session.end_reason = req.reason
            if state.is_bridge_online(session.bridge_id):
                try:
                    await _send_to_bridge(
                        session.bridge_id,
                        {"type": "end_session", "call_id": call_id, "reason": req.reason},
                    )
                except HTTPException:
                    pass
        return session

    @app.get("/api/calls/{call_id}/events")
    async def get_call_events(
        call_id: str,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> list[dict[str, Any]]:
        if call_id not in state.calls:
            raise HTTPException(status_code=404, detail="Call session not found.")
        return state.call_events.get(call_id, [])

    @app.get("/api/calls/{call_id}/approvals", response_model=list[ApprovalRequestRecord])
    async def list_approvals(
        call_id: str,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> list[ApprovalRequestRecord]:
        if call_id not in state.calls:
            raise HTTPException(status_code=404, detail="Call session not found.")
        now = utcnow()
        items = []
        for rec in state.approvals.values():
            if rec.call_id == call_id:
                if rec.status == ApprovalStatus.PENDING and now > rec.expires_at:
                    rec.status = ApprovalStatus.EXPIRED
                items.append(rec)
        return items

    @app.post("/api/approvals/{approval_id}/decide", response_model=ApprovalRequestRecord)
    async def decide_approval(
        approval_id: str,
        req: ApprovalDecisionRequest,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> ApprovalRequestRecord:
        async with state._lock:
            rec = state.approvals.get(approval_id)
            if not rec:
                raise HTTPException(status_code=404, detail="Approval request not found.")
            if rec.status != ApprovalStatus.PENDING:
                raise HTTPException(
                    status_code=409,
                    detail=f"Approval already resolved with status '{rec.status.value}'.",
                )
            if utcnow() > rec.expires_at:
                rec.status = ApprovalStatus.EXPIRED
                raise HTTPException(status_code=410, detail="Approval request expired.")

            selected_option_id: str | None = None
            if req.decision == "approve":
                selected_option_id = state.resolve_approval_option(
                    rec, "approve", req.option_id
                )
                if not selected_option_id:
                    raise HTTPException(
                        status_code=400,
                        detail="No valid approval option_id available for this request.",
                    )
                rec.status = ApprovalStatus.APPROVED
            else:
                selected_option_id = state.resolve_approval_option(
                    rec, "reject", req.option_id
                )
                rec.status = ApprovalStatus.REJECTED

            rec.selected_option_id = selected_option_id
            rec.decided_at = utcnow()
            rec.decided_by = auth["user_id"]

        await _send_to_bridge(
            rec.bridge_id,
            {
                "type": "approval_decision",
                "approval_id": rec.approval_id,
                "call_id": rec.call_id,
                "decision": req.decision,
                "option_id": rec.selected_option_id,
            },
        )
        return rec

    @app.websocket("/ws/bridge")
    async def bridge_websocket(ws: WebSocket):
        token = ws.headers.get("x-bridge-secret") or ws.query_params.get("token")
        if not verify_bridge_token(token, cfg):
            await ws.close(code=4401, reason="Unauthorized bridge")
            return

        await ws.accept()
        bridge_id: str | None = None
        try:
            while True:
                raw = await ws.receive_text()
                msg = json.loads(raw)
                msg_type = msg.get("type")

                if msg_type == "register":
                    bridge_id = str(msg.get("bridge_id") or "win-pc-primary")
                    state.register_bridge(
                        bridge_id,
                        ws,
                        antigravity_ready=bool(msg.get("antigravity_ready", False)),
                        allowed_workspaces=list(msg.get("allowed_workspaces", [])),
                        default_workspace=msg.get("default_workspace"),
                    )
                    await ws.send_text(
                        json.dumps({"type": "registered", "bridge_id": bridge_id})
                    )

                elif msg_type == "heartbeat" and bridge_id:
                    state.update_bridge_heartbeat(
                        bridge_id,
                        antigravity_ready=msg.get("antigravity_ready"),
                    )
                    await ws.send_text(json.dumps({"type": "heartbeat_ack"}))

                elif msg_type == "session_ready" and bridge_id:
                    call_id = msg.get("call_id")
                    session = state.calls.get(call_id)
                    if session:
                        session.status = CallStatus.ACTIVE
                        session.acp_session_id = msg.get("acp_session_id")
                        state.add_call_event(call_id, msg)

                elif msg_type == "session_error" and bridge_id:
                    call_id = msg.get("call_id")
                    session = state.calls.get(call_id)
                    if session:
                        session.status = CallStatus.FAILED
                        session.end_reason = msg.get("error")
                        state.add_call_event(call_id, msg)

                elif msg_type in ("agent_update", "prompt_result") and bridge_id:
                    call_id = msg.get("call_id")
                    if call_id in state.calls:
                        state.add_call_event(call_id, msg)

                elif msg_type == "approval_request" and bridge_id:
                    call_id = str(msg.get("call_id", ""))
                    if call_id in state.calls:
                        rec = state.create_approval(
                            approval_id=str(msg["approval_id"]),
                            call_id=call_id,
                            bridge_id=bridge_id,
                            tool_name=str(msg.get("tool_name", "")),
                            title=str(msg.get("title", "")),
                            kind=str(msg.get("kind", "")),
                            locations=list(msg.get("locations", [])),
                            raw_input=dict(msg.get("raw_input", {})),
                            options=list(msg.get("options", [])),
                        )
                        state.add_call_event(
                            call_id,
                            {
                                "type": "approval_request",
                                "approval_id": rec.approval_id,
                                "tool_name": rec.tool_name,
                                "title": rec.title,
                            },
                        )

        except WebSocketDisconnect:
            pass
        finally:
            if bridge_id:
                state.mark_bridge_offline(bridge_id, ws)

    return app


app = create_app()
