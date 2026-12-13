"""FastAPI application for RP CALL backend."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse

from pc_bridge.audit import AuditLogger

from .auth import (
    AuthRateLimiter,
    require_bridge_or_client_auth,
    require_client_auth,
    verify_bridge_token,
    verify_client_token,
)
from .config import BackendSettings, get_settings
from .fcm_service import FcmSender, FirebaseFcmService
from .livekit_tokens import create_livekit_token
from .models import (
    ApprovalDecisionRequest,
    ApprovalRequestRecord,
    ApprovalStatus,
    BridgeConnectionState,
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
    StandalonePromptRequest,
    StartCallRequest,
)
from .state import BackendState, utcnow

logger = logging.getLogger("rp_call.backend")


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
    audit = AuditLogger(cfg.rp_audit_log_dir)
    auth_limiter = AuthRateLimiter(max_failures=10, window_seconds=60.0)

    async def _broadcast_clients(
        payload: dict[str, Any],
        *,
        target_device_id: str | None = None,
    ):
        text = json.dumps(payload, default=str)
        if target_device_id and target_device_id in state.client_sockets:
            targets = [(target_device_id, state.client_sockets[target_device_id])]
        elif target_device_id:
            targets = []
        else:
            targets = list(state.client_sockets.items())

        for key, ws in targets:
            try:
                await ws.send_text(text)
            except Exception:
                state.unregister_client_socket(key, ws)

    async def _send_to_bridge(bridge_id: str, payload: dict[str, Any]):
        ws = state.bridge_sockets.get(bridge_id)
        if not ws or not state.is_bridge_online(bridge_id):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="PC bridge is offline.",
            )
        try:
            await ws.send_text(json.dumps(payload, default=str))
        except Exception as exc:
            state.mark_bridge_offline(bridge_id, ws, reason=str(exc))
            await _broadcast_clients(
                {
                    "type": "bridge_status",
                    "bridges": [b.model_dump(mode="json") for b in state.list_effective_bridges()],
                }
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to reach PC bridge: {exc}",
            ) from exc

    async def _sweep_expirations_once():
        async with state._lock:
            expired_approvals = state.sweep_expired_approvals()
            expired_calls = state.sweep_expired_calls()

        for rec in expired_approvals:
            audit.record(
                "approval_expired",
                approval_id=rec.approval_id,
                call_id=rec.call_id,
                tool_name=rec.tool_name,
            )
            if state.is_bridge_online(rec.bridge_id):
                try:
                    await _send_to_bridge(
                        rec.bridge_id,
                        {
                            "type": "approval_decision",
                            "approval_id": rec.approval_id,
                            "call_id": rec.call_id,
                            "decision": "reject",
                            "option_id": rec.selected_option_id,
                            "reason": "expired",
                        },
                    )
                except HTTPException:
                    pass
            await _broadcast_clients(
                {
                    "type": "approval_resolved",
                    "approval": rec.model_dump(mode="json"),
                }
            )

        for session in expired_calls:
            audit.record(
                "outbound_call_expired",
                call_id=session.call_id,
                device_id=session.device_id,
            )
            await _broadcast_clients(
                {
                    "type": "call_status",
                    "call": session.model_dump(mode="json"),
                },
                target_device_id=session.device_id,
            )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async def _sweeper():
            while True:
                try:
                    await asyncio.sleep(1.0)
                    await _sweep_expirations_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Expiration sweep error: %s", exc)

        sweeper_task = asyncio.create_task(_sweeper())
        try:
            yield
        finally:
            sweeper_task.cancel()
            await asyncio.gather(sweeper_task, return_exceptions=True)

    app = FastAPI(
        title="RP CALL Backend",
        version="0.3.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def auth_failure_rate_limit_middleware(request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"
        if auth_limiter.is_limited(client_ip):
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Too many failed authentication attempts. Try again later."},
            )
        response = await call_next(request)
        if response.status_code == status.HTTP_401_UNAUTHORIZED:
            auth_limiter.record_failure(client_ip)
        return response
    app.state.settings = cfg
    app.state.store = state

    # Override dependency when custom settings are passed (useful in tests)
    def _get_cfg() -> BackendSettings:
        return cfg

    app.dependency_overrides[get_settings] = _get_cfg

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        primary = state.get_primary_online_bridge()
        bridges = state.list_effective_bridges()
        conn_state = (
            primary.connection_state
            if primary
            else (bridges[0].connection_state if bridges else BridgeConnectionState.DISCONNECTED)
        )
        active = sum(
            1
            for c in state.calls.values()
            if c.status in (CallStatus.RINGING, CallStatus.ANSWERED, CallStatus.CONNECTING, CallStatus.ACTIVE)
        )
        pending_approvals = sum(
            1
            for a in state.list_approvals(limit=200)
            if a.status == ApprovalStatus.PENDING
        )
        return HealthResponse(
            status="ok",
            bridge_online=primary is not None,
            antigravity_ready=bool(primary and primary.antigravity_ready),
            connection_state=conn_state,
            fcm_configured=fcm.is_configured,
            active_calls=active,
            pending_approvals=pending_approvals,
        )

    @app.post("/api/devices/register", response_model=DeviceRecord)
    async def register_device(
        req: DeviceRegisterRequest,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> DeviceRecord:
        rec = state.register_device(auth["user_id"], req)
        audit.record("device_registered", device_id=rec.device_id, user_id=rec.user_id)
        return rec

    @app.get("/api/bridge/status", response_model=list[BridgeStatusRecord])
    async def bridge_status(
        _: dict[str, str] = Depends(require_client_auth),
    ) -> list[BridgeStatusRecord]:
        return state.list_effective_bridges()

    @app.post("/api/calls/start", response_model=JoinCallResponse)
    async def start_call(
        req: StartCallRequest,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> JoinCallResponse:
        if auth.get("device_id") != req.device_id or req.device_id not in state.devices:
            raise HTTPException(status_code=403, detail="Registered calling device is required.")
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
        has_ws = device is not None and state.has_connected_client(device.device_id)
        if not device or (not device.fcm_token and not has_ws):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No registered Android device with an FCM token.",
            )
        if not fcm.is_configured and not has_ws:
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

        fcm_sent = False
        fcm_err: Exception | None = None
        if fcm.is_configured and device.fcm_token:
            try:
                await fcm.send_incoming_call(device.fcm_token, session)
                fcm_sent = True
            except Exception as exc:
                fcm_err = exc

        if has_ws:
            await _broadcast_clients(
                {
                    "type": "incoming_call",
                    "call": {
                        "call_id": session.call_id,
                        "room_name": session.room_name,
                        "bridge_id": session.bridge_id,
                        "caller_name": session.caller_name,
                        "reason": session.reason or "Antigravity is calling",
                        "workspace": session.workspace or "",
                        "created_at": session.created_at.isoformat(),
                        "expires_at": (session.expires_at or session.created_at).isoformat(),
                    },
                },
                target_device_id=device.device_id,
            )

        if fcm_err and not has_ws:
            session.status = CallStatus.FAILED
            session.ended_at = utcnow()
            session.end_reason = f"fcm_failed: {fcm_err}"
            audit.record("outbound_call_failed", call_id=session.call_id, error=str(fcm_err))
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to deliver FCM push: {fcm_err}",
            ) from fcm_err

        audit.record(
            "outbound_call_initiated",
            call_id=session.call_id,
            device_id=device.device_id,
            fcm_sent=fcm_sent,
            ws_sent=has_ws,
        )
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
        caller_device = (req.device_id if req and req.device_id else None) or auth["device_id"]
        if caller_device != auth["device_id"]:
            raise HTTPException(status_code=403, detail="Device identity does not match authenticated client.")
        ok, err_detail = state.is_device_authorized(caller_device, session=session)
        if not ok:
            raise HTTPException(status_code=403, detail=err_detail)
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
        audit.record("outbound_call_answered", call_id=call_id, device_id=caller_device or session.device_id)
        await _broadcast_clients(
            {"type": "call_status", "call": session.model_dump(mode="json")},
            target_device_id=session.device_id,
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
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> CallSession:
        session = state.calls.get(call_id)
        if not session:
            raise HTTPException(status_code=404, detail="Call session not found.")
        caller_device = req.device_id or auth["device_id"]
        if caller_device != auth["device_id"]:
            raise HTTPException(status_code=403, detail="Device identity does not match authenticated client.")
        ok, err_detail = state.is_device_authorized(caller_device, session=session)
        if not ok:
            raise HTTPException(status_code=403, detail=err_detail)
        if session.status in (CallStatus.RINGING, CallStatus.ANSWERED):
            session.status = CallStatus.REJECTED
            session.ended_at = utcnow()
            session.end_reason = req.reason
            audit.record("outbound_call_declined", call_id=call_id, device_id=caller_device or session.device_id, reason=req.reason)
            await _broadcast_clients(
                {"type": "call_status", "call": session.model_dump(mode="json")},
                target_device_id=session.device_id,
            )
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
        if session.status in (
            CallStatus.ENDED,
            CallStatus.EXPIRED,
            CallStatus.FAILED,
            CallStatus.REJECTED,
        ):
            raise HTTPException(
                status_code=409,
                detail=f"Call session cannot be joined in status '{session.status.value}'.",
            )
        clean_device_id = device_id.strip()
        if not clean_device_id or clean_device_id not in state.devices:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Unknown or unregistered device_id.",
            )
        identity = f"android-{clean_device_id}"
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
            await _broadcast_clients(
                {"type": "call_status", "call": session.model_dump(mode="json")},
                target_device_id=session.device_id,
            )
            if state.is_bridge_online(session.bridge_id):
                try:
                    await _send_to_bridge(
                        session.bridge_id,
                        {"type": "end_session", "call_id": call_id, "reason": req.reason},
                    )
                except HTTPException:
                    pass
        return session

    @app.post("/api/acp/prompt")
    async def send_standalone_prompt(
        req: StandalonePromptRequest,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> dict[str, str]:
        if not cfg.rp_allow_remote_prompt:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Remote standalone ACP prompts are disabled (RP_ALLOW_REMOTE_PROMPT=false).",
            )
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
        task_id = f"standalone-{uuid4().hex[:12]}"
        workspace = req.workspace or bridge.default_workspace
        audit.record(
            "standalone_prompt_queued",
            task_id=task_id,
            bridge_id=bridge.bridge_id,
            actor=auth.get("user_id", ""),
        )
        await _send_to_bridge(
            bridge.bridge_id,
            {
                "type": "standalone_prompt",
                "task_id": task_id,
                "call_id": "standalone",
                "text": req.text,
                "workspace": workspace,
            },
        )
        return {"status": "queued", "task_id": task_id, "bridge_id": bridge.bridge_id}

    @app.get("/api/approvals", response_model=list[ApprovalRequestRecord])
    async def list_all_approvals(
        status_filter: str | None = None,
        call_id: str | None = None,
        limit: int = 100,
        _: dict[str, str] = Depends(require_client_auth),
    ) -> list[ApprovalRequestRecord]:
        return state.list_approvals(
            status_filter=status_filter,
            call_id=call_id,
            limit=max(1, min(limit, 500)),
        )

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
        return state.list_approvals(call_id=call_id, limit=200)

    @app.post("/api/approvals/{approval_id}/decide", response_model=ApprovalRequestRecord)
    async def decide_approval(
        approval_id: str,
        req: ApprovalDecisionRequest,
        auth: dict[str, str] = Depends(require_client_auth),
    ) -> ApprovalRequestRecord:
        req_device_id = (req.device_id or auth["device_id"] or "").strip()
        expired_notify: ApprovalRequestRecord | None = None
        async with state._lock:
            rec = state.approvals.get(approval_id)
            if not rec:
                raise HTTPException(status_code=404, detail="Approval request not found.")
            call_session = state.calls.get(rec.call_id)
            ok, err_detail = state.is_device_authorized(req_device_id, session=call_session)
            if not ok:
                audit.record(
                    "approval_unauthorized_device",
                    approval_id=approval_id,
                    device_id=req_device_id,
                    user_id=auth["user_id"],
                )
                raise HTTPException(status_code=403, detail=err_detail)
            if rec.status != ApprovalStatus.PENDING:
                raise HTTPException(
                    status_code=409,
                    detail=f"Approval already resolved with status '{rec.status.value}'.",
                )
            if utcnow() > rec.expires_at:
                rec.status = ApprovalStatus.EXPIRED
                rec.decided_at = utcnow()
                rec.decided_by = "system_timeout"
                rec.selected_option_id = state.resolve_approval_option(rec, "reject", None)
                expired_notify = rec
            else:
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
                rec.decided_by_device_id = req_device_id or None

        if expired_notify is not None:
            audit.record("approval_expired", approval_id=approval_id)
            if state.is_bridge_online(expired_notify.bridge_id):
                try:
                    await _send_to_bridge(
                        expired_notify.bridge_id,
                        {
                            "type": "approval_decision",
                            "approval_id": expired_notify.approval_id,
                            "call_id": expired_notify.call_id,
                            "decision": "reject",
                            "option_id": expired_notify.selected_option_id,
                            "reason": "expired",
                        },
                    )
                except HTTPException:
                    pass
            await _broadcast_clients(
                {"type": "approval_resolved", "approval": expired_notify.model_dump(mode="json")}
            )
            raise HTTPException(status_code=410, detail="Approval request expired.")

        audit.record(
            "approval_decided",
            approval_id=rec.approval_id,
            call_id=rec.call_id,
            decision=req.decision,
            status=rec.status.value,
            option_id=rec.selected_option_id,
            device_id=req_device_id,
            user_id=auth["user_id"],
        )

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
        await _broadcast_clients(
            {"type": "approval_resolved", "approval": rec.model_dump(mode="json")}
        )
        return rec

    @app.websocket("/ws/client")
    async def client_websocket(ws: WebSocket):
        client_ip = ws.client.host if ws.client else "unknown"
        if auth_limiter.is_limited(client_ip):
            await ws.close(code=4429, reason="Too many failed authentication attempts")
            return
        token = ws.headers.get("authorization")
        if not verify_client_token(token, cfg):
            auth_limiter.record_failure(client_ip)
            await ws.close(code=4401, reason="Unauthorized client")
            return

        device_id = (ws.headers.get("x-device-id") or "").strip()
        if not device_id or device_id not in state.devices:
            await ws.close(code=4403, reason="Unregistered device")
            return

        client_key = device_id or f"anon-{uuid4().hex[:8]}"
        await ws.accept()
        previous_ws = state.register_client_socket(client_key, ws)
        if previous_ws is not None:
            try:
                await previous_ws.close(code=4009, reason="Replaced by newer client socket")
            except Exception:
                pass

        # Send immediate state snapshot so off-call UI syncs without waiting
        ringing_call = None
        if device_id:
            for c in state.calls.values():
                if c.device_id == device_id and c.status == CallStatus.RINGING:
                    if not (c.expires_at and utcnow() > c.expires_at):
                        ringing_call = {
                            "call_id": c.call_id,
                            "room_name": c.room_name,
                            "bridge_id": c.bridge_id,
                            "caller_name": c.caller_name,
                            "reason": c.reason or "Antigravity is calling",
                            "workspace": c.workspace or "",
                            "created_at": c.created_at.isoformat(),
                            "expires_at": (c.expires_at or c.created_at).isoformat(),
                        }
                        break

        snapshot = {
            "type": "snapshot",
            "bridges": [b.model_dump(mode="json") for b in state.list_effective_bridges()],
            "approvals": [a.model_dump(mode="json") for a in state.list_approvals(limit=100)],
            "incoming_call": ringing_call,
        }
        try:
            await ws.send_text(json.dumps(snapshot, default=str))
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if msg.get("type") == "ping":
                    await ws.send_text(json.dumps({"type": "pong", "ts": utcnow().isoformat()}))
        except WebSocketDisconnect:
            pass
        finally:
            state.unregister_client_socket(client_key, ws)

    @app.websocket("/ws/bridge")
    async def bridge_websocket(ws: WebSocket):
        client_ip = ws.client.host if ws.client else "unknown"
        if auth_limiter.is_limited(client_ip):
            await ws.close(code=4429, reason="Too many failed authentication attempts")
            return
        token = ws.headers.get("x-bridge-secret")
        if not verify_bridge_token(token, cfg):
            auth_limiter.record_failure(client_ip)
            await ws.close(code=4401, reason="Unauthorized bridge")
            return

        await ws.accept()
        bridge_id: str | None = None
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                    if not isinstance(msg, dict):
                        raise ValueError("WebSocket message must be a JSON object")
                    msg_type = msg.get("type")

                    if msg_type == "register":
                        bridge_id = str(msg.get("bridge_id") or "win-pc-primary")
                        _, previous_ws = state.register_bridge(
                            bridge_id,
                            ws,
                            antigravity_ready=bool(msg.get("antigravity_ready", False)),
                            allowed_workspaces=list(msg.get("allowed_workspaces", [])),
                            default_workspace=msg.get("default_workspace"),
                            connection_state=msg.get("connection_state"),
                            acp_alive=msg.get("acp_alive"),
                            status_detail=msg.get("status_detail"),
                            active_sessions=int(msg.get("active_sessions", 0) or 0),
                        )
                        if previous_ws is not None:
                            try:
                                await previous_ws.close(code=4009, reason="Replaced by newer bridge session")
                            except Exception:
                                pass
                        await ws.send_text(
                            json.dumps({"type": "registered", "bridge_id": bridge_id})
                        )
                        await _broadcast_clients(
                            {
                                "type": "bridge_status",
                                "bridges": [b.model_dump(mode="json") for b in state.list_effective_bridges()],
                            }
                        )

                    elif msg_type == "heartbeat" and bridge_id:
                        state.update_bridge_heartbeat(
                            bridge_id,
                            antigravity_ready=msg.get("antigravity_ready"),
                            connection_state=msg.get("connection_state"),
                            acp_alive=msg.get("acp_alive"),
                            status_detail=msg.get("status_detail"),
                            active_sessions=msg.get("active_sessions"),
                        )
                        await ws.send_text(json.dumps({"type": "heartbeat_ack"}))
                        await _broadcast_clients(
                            {
                                "type": "bridge_status",
                                "bridges": [b.model_dump(mode="json") for b in state.list_effective_bridges()],
                            }
                        )

                    elif msg_type == "session_ready" and bridge_id:
                        call_id = msg.get("call_id")
                        session = state.calls.get(call_id)
                        if session:
                            session.status = CallStatus.ACTIVE
                            session.acp_session_id = msg.get("acp_session_id")
                            state.add_call_event(call_id, msg)
                            await _broadcast_clients(
                                {"type": "call_status", "call": session.model_dump(mode="json")},
                                target_device_id=session.device_id,
                            )

                    elif msg_type == "session_error" and bridge_id:
                        call_id = msg.get("call_id")
                        session = state.calls.get(call_id)
                        if session:
                            session.status = CallStatus.FAILED
                            session.end_reason = msg.get("error")
                            state.add_call_event(call_id, msg)
                            await _broadcast_clients(
                                {"type": "call_status", "call": session.model_dump(mode="json")},
                                target_device_id=session.device_id,
                            )

                    elif msg_type in ("agent_update", "prompt_result", "standalone_result") and bridge_id:
                        call_id = str(msg.get("call_id") or "standalone")
                        state.add_call_event(call_id, msg)
                        await _broadcast_clients({"type": msg_type, "event": msg})

                    elif msg_type == "approval_request" and bridge_id:
                        approval_id = str(msg.get("approval_id") or "").strip()
                        if not approval_id:
                            raise ValueError("Missing approval_id in approval_request")
                        call_id = str(msg.get("call_id") or "standalone")
                        rec = state.create_approval(
                            approval_id=approval_id,
                            call_id=call_id,
                            bridge_id=bridge_id,
                            tool_name=str(msg.get("tool_name", "")),
                            title=str(msg.get("title", "")),
                            kind=str(msg.get("kind", "")),
                            locations=list(msg.get("locations", [])),
                            raw_input=dict(msg.get("raw_input", {})),
                            options=list(msg.get("options", [])),
                            source=msg.get("source"),
                            workspace=msg.get("workspace"),
                            command_or_path=msg.get("command_or_path"),
                            explanation=msg.get("explanation"),
                            risk_level=msg.get("risk_level"),
                            requires_confirmation=msg.get("requires_confirmation"),
                        )
                        state.add_call_event(
                            call_id,
                            {
                                "type": "approval_request",
                                "approval_id": rec.approval_id,
                                "tool_name": rec.tool_name,
                                "title": rec.title,
                                "risk_level": rec.risk_level.value,
                            },
                        )
                        audit.record(
                            "approval_requested",
                            approval_id=rec.approval_id,
                            call_id=rec.call_id,
                            source=rec.source,
                            tool_name=rec.tool_name,
                            risk_level=rec.risk_level.value,
                            workspace=rec.workspace,
                        )
                        await _broadcast_clients(
                            {
                                "type": "approval_request",
                                "approval": rec.model_dump(mode="json"),
                            }
                        )
                        if fcm.is_configured:
                            call_obj = state.calls.get(call_id)
                            target_devices = (
                                [state.devices[call_obj.device_id]]
                                if call_obj and call_obj.device_id in state.devices
                                else list(state.devices.values())
                            )
                            for dev in target_devices:
                                if dev.fcm_token:
                                    try:
                                        await fcm.send_approval_request(dev.fcm_token, rec)
                                    except Exception as exc:
                                        logger.warning("FCM approval push failed: %s", exc)
                except (json.JSONDecodeError, KeyError, ValueError) as exc:
                    logger.warning("Ignoring malformed /ws/bridge message: %s", exc)
                    continue

        except WebSocketDisconnect:
            pass
        finally:
            if bridge_id:
                state.mark_bridge_offline(bridge_id, ws, reason="WebSocket disconnected")
                await _broadcast_clients(
                    {
                        "type": "bridge_status",
                        "bridges": [b.model_dump(mode="json") for b in state.list_effective_bridges()],
                    }
                )

    return app


app = create_app()
