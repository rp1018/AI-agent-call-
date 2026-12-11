"""In-memory state store for devices, bridges, calls, events, and approvals."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import WebSocket

from .models import (
    ApprovalOption,
    ApprovalRequestRecord,
    ApprovalStatus,
    BridgeStatusRecord,
    CallSession,
    CallStatus,
    DeviceRecord,
    DeviceRegisterRequest,
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BackendState:
    def __init__(self, heartbeat_ttl_seconds: int = 20, approval_ttl_seconds: int = 90):
        self.heartbeat_ttl = timedelta(seconds=heartbeat_ttl_seconds)
        self.approval_ttl = timedelta(seconds=approval_ttl_seconds)
        self.devices: dict[str, DeviceRecord] = {}
        self.bridges: dict[str, BridgeStatusRecord] = {}
        self.bridge_sockets: dict[str, WebSocket] = {}
        self.calls: dict[str, CallSession] = {}
        self.call_events: dict[str, list[dict[str, Any]]] = {}
        self.approvals: dict[str, ApprovalRequestRecord] = {}
        self._lock = asyncio.Lock()

    def register_device(self, user_id: str, req: DeviceRegisterRequest) -> DeviceRecord:
        record = DeviceRecord(
            device_id=req.device_id,
            user_id=user_id,
            platform=req.platform,
            device_name=req.device_name,
            app_version=req.app_version,
            fcm_token=req.fcm_token,
            registered_at=utcnow(),
        )
        self.devices[req.device_id] = record
        return record

    def register_bridge(
        self,
        bridge_id: str,
        ws: WebSocket,
        *,
        antigravity_ready: bool,
        allowed_workspaces: list[str],
        default_workspace: str | None,
    ) -> BridgeStatusRecord:
        now = utcnow()
        rec = BridgeStatusRecord(
            bridge_id=bridge_id,
            online=True,
            antigravity_ready=antigravity_ready,
            allowed_workspaces=allowed_workspaces,
            default_workspace=default_workspace,
            last_heartbeat=now,
            connected_at=now,
        )
        self.bridges[bridge_id] = rec
        self.bridge_sockets[bridge_id] = ws
        return rec

    def update_bridge_heartbeat(
        self,
        bridge_id: str,
        *,
        antigravity_ready: bool | None = None,
    ) -> BridgeStatusRecord | None:
        rec = self.bridges.get(bridge_id)
        if not rec:
            return None
        rec.online = True
        rec.last_heartbeat = utcnow()
        if antigravity_ready is not None:
            rec.antigravity_ready = antigravity_ready
        return rec

    def mark_bridge_offline(self, bridge_id: str, ws: WebSocket | None = None):
        current_ws = self.bridge_sockets.get(bridge_id)
        if ws is not None and current_ws is not None and current_ws is not ws:
            return
        self.bridge_sockets.pop(bridge_id, None)
        rec = self.bridges.get(bridge_id)
        if rec:
            rec.online = False
            rec.antigravity_ready = False

    def is_bridge_online(self, bridge_id: str) -> bool:
        rec = self.bridges.get(bridge_id)
        if not rec or not rec.online or bridge_id not in self.bridge_sockets:
            return False
        if rec.last_heartbeat and (utcnow() - rec.last_heartbeat) > self.heartbeat_ttl:
            return False
        return True

    def get_primary_online_bridge(self, preferred_id: str | None = None) -> BridgeStatusRecord | None:
        if preferred_id and self.is_bridge_online(preferred_id):
            return self.bridges[preferred_id]
        for bid, rec in self.bridges.items():
            if self.is_bridge_online(bid):
                return rec
        return None

    def create_call(
        self,
        *,
        user_id: str,
        device_id: str,
        bridge_id: str,
        workspace: str | None,
        status: CallStatus = CallStatus.CONNECTING,
        caller_name: str = "Antigravity",
        reason: str | None = None,
        expires_at: datetime | None = None,
    ) -> CallSession:
        call_id = str(uuid4())
        room_name = f"rp-call-{call_id[:8]}"
        session = CallSession(
            call_id=call_id,
            user_id=user_id,
            device_id=device_id,
            bridge_id=bridge_id,
            room_name=room_name,
            workspace=workspace,
            caller_name=caller_name,
            reason=reason,
            status=status,
            created_at=utcnow(),
            expires_at=expires_at,
        )
        self.calls[call_id] = session
        self.call_events[call_id] = []
        return session

    def get_target_device(self, device_id: str | None) -> DeviceRecord | None:
        if device_id:
            return self.devices.get(device_id)
        # Pick most recently registered device with an FCM token
        candidates = [d for d in self.devices.values() if d.fcm_token]
        if not candidates:
            return None
        candidates.sort(key=lambda d: d.registered_at, reverse=True)
        return candidates[0]

    def has_active_or_ringing_call(self, device_id: str) -> bool:
        now = utcnow()
        for c in self.calls.values():
            if c.device_id != device_id:
                continue
            if c.status == CallStatus.RINGING and c.expires_at and now > c.expires_at:
                c.status = CallStatus.EXPIRED
                c.ended_at = now
                c.end_reason = "ring_timeout"
                continue
            if c.status in (CallStatus.RINGING, CallStatus.ANSWERED, CallStatus.CONNECTING, CallStatus.ACTIVE):
                return True
        return False

    def add_call_event(self, call_id: str, event: dict[str, Any]):
        events = self.call_events.setdefault(call_id, [])
        events.append({"timestamp": utcnow().isoformat(), **event})
        if len(events) > 500:
            del events[: len(events) - 500]

    def create_approval(
        self,
        *,
        approval_id: str,
        call_id: str,
        bridge_id: str,
        tool_name: str,
        title: str,
        kind: str,
        locations: list[str],
        raw_input: dict[str, Any],
        options: list[dict[str, Any]],
    ) -> ApprovalRequestRecord:
        now = utcnow()
        parsed_options = [
            ApprovalOption(
                option_id=str(o.get("optionId", "")),
                name=str(o.get("name", "")),
                kind=str(o.get("kind", "")),
            )
            for o in options
        ]
        rec = ApprovalRequestRecord(
            approval_id=approval_id,
            call_id=call_id,
            bridge_id=bridge_id,
            tool_name=tool_name,
            title=title,
            kind=kind,
            locations=locations,
            raw_input=raw_input,
            options=parsed_options,
            status=ApprovalStatus.PENDING,
            created_at=now,
            expires_at=now + self.approval_ttl,
        )
        self.approvals[approval_id] = rec
        return rec

    def resolve_approval_option(
        self,
        rec: ApprovalRequestRecord,
        decision: str,
        requested_option_id: str | None,
    ) -> str | None:
        if requested_option_id:
            valid_ids = {o.option_id for o in rec.options}
            if requested_option_id in valid_ids:
                return requested_option_id
            return None

        target_kinds = (
            ("allow_once", "allow")
            if decision == "approve"
            else ("reject_once", "reject", "deny")
        )
        for kind in target_kinds:
            for opt in rec.options:
                if opt.kind == kind:
                    return opt.option_id
        for opt in rec.options:
            if decision == "approve" and "allow" in opt.kind:
                return opt.option_id
            if decision == "reject" and ("reject" in opt.kind or "deny" in opt.kind):
                return opt.option_id
        return None
