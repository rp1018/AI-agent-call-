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
    BridgeConnectionState,
    BridgeStatusRecord,
    CallSession,
    CallStatus,
    DeviceRecord,
    DeviceRegisterRequest,
    RiskLevel,
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def classify_approval_risk(
    tool_name: str,
    title: str,
    kind: str,
    locations: list[str],
    raw_input: dict[str, Any],
) -> tuple[RiskLevel, bool, str | None, str]:
    """Compute server-side risk level, confirmation requirement, command/path summary, and explanation."""
    cmd = raw_input.get("CommandLine") or raw_input.get("command") or raw_input.get("cmd")
    path_val = (
        raw_input.get("TargetFile")
        or raw_input.get("target_file")
        or raw_input.get("Path")
        or raw_input.get("path")
        or raw_input.get("DirectoryPath")
        or (locations[0] if locations else None)
    )
    command_or_path = str(cmd or path_val or "").strip() or None

    combined = f"{tool_name} {title} {kind} {command_or_path or ''}".lower()
    high_tokens = (
        "run_command",
        "execute",
        "command",
        "terminal",
        "shell",
        "powershell",
        "bash",
        "delete",
        "remove",
        "rmdir",
        "rm ",
        "del ",
        "unlink",
        "truncate",
        "drop ",
        "reset --hard",
        "push --force",
        "kill",
        "registry",
        "format",
    )
    medium_tokens = (
        "edit",
        "write",
        "replace",
        "create",
        "patch",
        "append",
        "move",
        "rename",
        "mkdir",
    )
    low_tokens = ("read", "view", "list", "search", "grep", "find", "stat", "inspect")

    if kind.lower() in ("execute", "delete", "command") or any(t in combined for t in high_tokens):
        risk = RiskLevel.HIGH
        requires_confirmation = True
        explanation = (
            f"Runs shell command or destructive action via {tool_name or kind}."
            if cmd
            else f"Potentially destructive or privileged operation ({title or tool_name})."
        )
    elif kind.lower() in ("edit", "write") or any(t in combined for t in medium_tokens):
        risk = RiskLevel.MEDIUM
        requires_confirmation = False
        explanation = f"Modifies files in workspace via {tool_name or kind}."
    elif kind.lower() in ("read", "search") or any(t in combined for t in low_tokens):
        risk = RiskLevel.LOW
        requires_confirmation = False
        explanation = f"Reads or inspects workspace data via {tool_name or kind}."
    else:
        risk = RiskLevel.MEDIUM
        requires_confirmation = False
        explanation = f"Requests permission for tool {tool_name or kind}."

    return risk, requires_confirmation, command_or_path, explanation


class BackendState:
    def __init__(self, heartbeat_ttl_seconds: int = 20, approval_ttl_seconds: int = 90):
        self.heartbeat_ttl = timedelta(seconds=heartbeat_ttl_seconds)
        self.approval_ttl = timedelta(seconds=approval_ttl_seconds)
        self.devices: dict[str, DeviceRecord] = {}
        self.bridges: dict[str, BridgeStatusRecord] = {}
        self.bridge_sockets: dict[str, WebSocket] = {}
        self.client_sockets: dict[str, WebSocket] = {}
        self.calls: dict[str, CallSession] = {}
        self.call_events: dict[str, list[dict[str, Any]]] = {}
        self.standalone_events: list[dict[str, Any]] = []
        self.approvals: dict[str, ApprovalRequestRecord] = {}
        self._lock = asyncio.Lock()

    def register_client_socket(self, client_key: str, ws: WebSocket) -> WebSocket | None:
        previous = self.client_sockets.get(client_key)
        self.client_sockets[client_key] = ws
        if previous is not None and previous is not ws:
            return previous
        return None

    def unregister_client_socket(self, client_key: str, ws: WebSocket):
        if self.client_sockets.get(client_key) is ws:
            self.client_sockets.pop(client_key, None)

    def has_connected_client(self, device_id: str | None = None) -> bool:
        if device_id:
            return device_id in self.client_sockets
        return len(self.client_sockets) > 0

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
        connection_state: str | None = None,
        acp_alive: bool | None = None,
        status_detail: str | None = None,
        active_sessions: int = 0,
    ) -> tuple[BridgeStatusRecord, WebSocket | None]:
        now = utcnow()
        previous_ws = self.bridge_sockets.get(bridge_id)
        if previous_ws is ws:
            previous_ws = None

        ready = bool(antigravity_ready)
        effective_acp_alive = ready if acp_alive is None else bool(acp_alive)
        resolved_state = self._resolve_bridge_state(
            raw_state=connection_state,
            online=True,
            antigravity_ready=ready,
        )
        rec = BridgeStatusRecord(
            bridge_id=bridge_id,
            online=True,
            antigravity_ready=ready,
            connection_state=resolved_state,
            acp_alive=effective_acp_alive,
            status_detail=status_detail,
            active_sessions=active_sessions,
            allowed_workspaces=allowed_workspaces,
            default_workspace=default_workspace,
            last_heartbeat=now,
            connected_at=now,
        )
        self.bridges[bridge_id] = rec
        self.bridge_sockets[bridge_id] = ws
        return rec, previous_ws

    def _resolve_bridge_state(
        self,
        *,
        raw_state: str | None,
        online: bool,
        antigravity_ready: bool,
    ) -> BridgeConnectionState:
        if not online:
            if raw_state == BridgeConnectionState.ERROR.value:
                return BridgeConnectionState.ERROR
            if raw_state == BridgeConnectionState.RECONNECTING.value:
                return BridgeConnectionState.RECONNECTING
            return BridgeConnectionState.DISCONNECTED

        if raw_state:
            try:
                parsed = BridgeConnectionState(raw_state)
            except ValueError:
                parsed = BridgeConnectionState.CONNECTED if antigravity_ready else BridgeConnectionState.ANTIGRAVITY_UNAVAILABLE
        else:
            parsed = BridgeConnectionState.CONNECTED if antigravity_ready else BridgeConnectionState.ANTIGRAVITY_UNAVAILABLE

        # Never claim Connected if Antigravity ACP is not actually ready
        if parsed == BridgeConnectionState.CONNECTED and not antigravity_ready:
            return BridgeConnectionState.ANTIGRAVITY_UNAVAILABLE
        return parsed

    def update_bridge_heartbeat(
        self,
        bridge_id: str,
        *,
        antigravity_ready: bool | None = None,
        connection_state: str | None = None,
        acp_alive: bool | None = None,
        status_detail: str | None = None,
        active_sessions: int | None = None,
    ) -> BridgeStatusRecord | None:
        rec = self.bridges.get(bridge_id)
        if not rec:
            return None
        rec.online = True
        rec.last_heartbeat = utcnow()
        if antigravity_ready is not None:
            rec.antigravity_ready = bool(antigravity_ready)
        if acp_alive is not None:
            rec.acp_alive = bool(acp_alive)
        else:
            rec.acp_alive = rec.antigravity_ready
        if status_detail is not None:
            rec.status_detail = status_detail
        if active_sessions is not None:
            rec.active_sessions = active_sessions
        rec.connection_state = self._resolve_bridge_state(
            raw_state=connection_state,
            online=True,
            antigravity_ready=rec.antigravity_ready,
        )
        return rec

    def mark_bridge_offline(self, bridge_id: str, ws: WebSocket | None = None, reason: str | None = None):
        current_ws = self.bridge_sockets.get(bridge_id)
        if ws is not None and current_ws is not None and current_ws is not ws:
            return
        self.bridge_sockets.pop(bridge_id, None)
        rec = self.bridges.get(bridge_id)
        if rec:
            rec.online = False
            rec.antigravity_ready = False
            rec.acp_alive = False
            rec.active_sessions = 0
            rec.connection_state = BridgeConnectionState.DISCONNECTED
            if reason:
                rec.status_detail = reason

    def is_bridge_online(self, bridge_id: str) -> bool:
        rec = self.bridges.get(bridge_id)
        if not rec or not rec.online or bridge_id not in self.bridge_sockets:
            return False
        if rec.last_heartbeat and (utcnow() - rec.last_heartbeat) > self.heartbeat_ttl:
            return False
        return True

    def effective_bridge_status(self, bridge_id: str) -> BridgeStatusRecord | None:
        rec = self.bridges.get(bridge_id)
        if not rec:
            return None
        online = self.is_bridge_online(bridge_id)
        copy = rec.model_copy()
        copy.online = online
        if not online:
            copy.antigravity_ready = False
            copy.acp_alive = False
            copy.active_sessions = 0
            copy.connection_state = BridgeConnectionState.DISCONNECTED
        else:
            copy.connection_state = self._resolve_bridge_state(
                raw_state=rec.connection_state.value,
                online=True,
                antigravity_ready=rec.antigravity_ready,
            )
        return copy

    def list_effective_bridges(self) -> list[BridgeStatusRecord]:
        result: list[BridgeStatusRecord] = []
        for bid in list(self.bridges.keys()):
            eff = self.effective_bridge_status(bid)
            if eff is not None:
                result.append(eff)
        return result

    def get_primary_online_bridge(self, preferred_id: str | None = None) -> BridgeStatusRecord | None:
        if preferred_id and self.is_bridge_online(preferred_id):
            return self.effective_bridge_status(preferred_id)
        for bid in list(self.bridges.keys()):
            if self.is_bridge_online(bid):
                return self.effective_bridge_status(bid)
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
        payload = {"timestamp": utcnow().isoformat(), **event}
        if call_id in self.calls:
            events = self.call_events.setdefault(call_id, [])
            events.append(payload)
            if len(events) > 500:
                del events[: len(events) - 500]
        else:
            self.standalone_events.append({"call_id": call_id, **payload})
            if len(self.standalone_events) > 500:
                del self.standalone_events[: len(self.standalone_events) - 500]

    def is_device_authorized(
        self,
        device_id: str | None,
        session: CallSession | None = None,
    ) -> tuple[bool, str]:
        did = (device_id or "").strip()
        if not did or did not in self.devices:
            return False, "Unregistered device cannot perform this action."
        if session and session.device_id and did and did != session.device_id:
            return False, "Device is not assigned to this call session."
        return True, ""

    def sweep_expired_approvals(self) -> list[ApprovalRequestRecord]:
        now = utcnow()
        expired: list[ApprovalRequestRecord] = []
        for rec in self.approvals.values():
            if rec.status == ApprovalStatus.PENDING and now > rec.expires_at:
                rec.status = ApprovalStatus.EXPIRED
                rec.decided_at = now
                rec.decided_by = "system_timeout"
                rec.selected_option_id = self.resolve_approval_option(rec, "reject", None)
                expired.append(rec)
        return expired

    def sweep_expired_calls(self) -> list[CallSession]:
        now = utcnow()
        expired: list[CallSession] = []
        for c in self.calls.values():
            if c.status == CallStatus.RINGING and c.expires_at and now > c.expires_at:
                c.status = CallStatus.EXPIRED
                c.ended_at = now
                c.end_reason = "ring_timeout"
                expired.append(c)
        return expired

    def list_approvals(
        self,
        *,
        status_filter: str | None = None,
        call_id: str | None = None,
        limit: int = 100,
    ) -> list[ApprovalRequestRecord]:
        self.sweep_expired_approvals()
        items = list(self.approvals.values())
        if call_id:
            items = [r for r in items if r.call_id == call_id]
        if status_filter:
            items = [r for r in items if r.status.value == status_filter]
        items.sort(key=lambda r: r.created_at, reverse=True)
        return items[:limit]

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
        source: str | None = None,
        workspace: str | None = None,
        command_or_path: str | None = None,
        explanation: str | None = None,
        risk_level: str | None = None,
        requires_confirmation: bool | None = None,
    ) -> ApprovalRequestRecord:
        now = utcnow()
        parsed_options = [
            ApprovalOption(
                option_id=str(o.get("optionId", o.get("option_id", ""))),
                name=str(o.get("name", "")),
                kind=str(o.get("kind", "")),
            )
            for o in options
        ]
        computed_risk, computed_confirm, computed_cmd, computed_expl = classify_approval_risk(
            tool_name=tool_name,
            title=title,
            kind=kind,
            locations=locations,
            raw_input=raw_input,
        )
        final_risk = computed_risk
        if risk_level:
            try:
                final_risk = RiskLevel(risk_level.lower())
            except ValueError:
                pass
        final_confirm = (
            bool(requires_confirmation)
            if requires_confirmation is not None
            else (computed_confirm or final_risk == RiskLevel.HIGH)
        )
        final_source = source or ("call" if call_id in self.calls else "standalone")
        inferred_workspace = workspace
        if not inferred_workspace:
            if call_id in self.calls and self.calls[call_id].workspace:
                inferred_workspace = self.calls[call_id].workspace
            elif bridge_id in self.bridges:
                inferred_workspace = self.bridges[bridge_id].default_workspace

        rec = ApprovalRequestRecord(
            approval_id=approval_id,
            call_id=call_id,
            bridge_id=bridge_id,
            source=final_source,
            tool_name=tool_name,
            title=title,
            kind=kind,
            workspace=inferred_workspace,
            command_or_path=command_or_path or computed_cmd,
            explanation=explanation or computed_expl,
            risk_level=final_risk,
            requires_confirmation=final_confirm,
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
