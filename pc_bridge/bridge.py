"""Windows PC Bridge daemon connecting Antigravity ACP to the RP CALL backend."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

import psutil
import websockets

from backend.state import classify_approval_risk

from .acp_client import AcpProcessClient, pick_runtime_option_id
from .audit import AuditLogger
from .config import BridgeSettings, get_bridge_settings
from .redaction import redact_text, redact_value
from .workspace_guard import WorkspaceGuard

STANDALONE_SESSION_KEY = "standalone"


class SingleInstanceLock:
    """PID lock preventing duplicate PC Bridge daemons and orphaned ACP trees."""

    def __init__(self, pid_file: str | Path):
        self.pid_path = Path(pid_file)
        self._acquired = False

    def acquire(self) -> bool:
        self.pid_path.parent.mkdir(parents=True, exist_ok=True)
        if self.pid_path.exists():
            try:
                existing_pid = int(self.pid_path.read_text(encoding="utf-8").strip())
                if existing_pid != os.getpid() and psutil.pid_exists(existing_pid):
                    proc = psutil.Process(existing_pid)
                    cmdline = " ".join(proc.cmdline()).lower()
                    if "pc_bridge.bridge" in cmdline:
                        return False
            except Exception:
                pass
        self.pid_path.write_text(str(os.getpid()), encoding="utf-8")
        self._acquired = True
        return True

    def release(self):
        if not self._acquired:
            return
        try:
            if self.pid_path.exists():
                val = self.pid_path.read_text(encoding="utf-8").strip()
                if val == str(os.getpid()):
                    self.pid_path.unlink()
        except Exception:
            pass
        self._acquired = False


@dataclass
class ManagedCallSession:
    call_id: str
    workspace: Path
    acp_client: AcpProcessClient
    acp_session_id: str
    is_standalone: bool = False
    prompt_task: asyncio.Task[None] | None = None
    pending_approvals: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    turn_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active_text_cb: Callable[[str], Awaitable[None]] | None = None
    active_tool_cb: Callable[[dict[str, Any]], Awaitable[None]] | None = None
    voice_runner: Any = None


class PcBridgeService:
    def __init__(self, settings: BridgeSettings | None = None):
        self.settings = settings or get_bridge_settings()
        self.allowed_workspaces = self.settings.parsed_allowed_workspaces()
        self.workspace_guard = WorkspaceGuard(self.allowed_workspaces)
        self.audit = AuditLogger(self.settings.rp_audit_log_dir)

        self.sessions: dict[str, ManagedCallSession] = {}
        self._standalone_lock = asyncio.Lock()
        self._starting_calls: set[str] = set()
        self._session_tasks: dict[str, asyncio.Task[None]] = {}
        self._ws: Any = None
        self._ws_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._connection_state: str = "disconnected"
        self._status_detail: str | None = None
        self._acp_verified_ready: bool = False
        self._health_task: asyncio.Task[None] | None = None

    def is_executable_present(self) -> bool:
        return shutil.which(self.settings.rp_agy_executable) is not None

    def _is_any_acp_alive(self) -> bool:
        return any(s.acp_client.is_alive for s in self.sessions.values())

    def is_antigravity_available(self) -> bool:
        if not self.is_executable_present():
            return False
        if self.settings.rp_enable_standby_acp:
            standalone = self.sessions.get(STANDALONE_SESSION_KEY)
            if standalone is not None:
                return standalone.acp_client.is_alive
            return self._acp_verified_ready or self._is_any_acp_alive()
        return True

    def current_status_payload(self) -> dict[str, Any]:
        exe_ok = self.is_executable_present()
        acp_alive = self._is_any_acp_alive()
        ready = self.is_antigravity_available()
        state = self._connection_state
        if not exe_ok or (self.settings.rp_enable_standby_acp and not ready and state == "connected"):
            state = "antigravity_unavailable"
            ready = False
        active_calls = sum(1 for k in self.sessions if k != STANDALONE_SESSION_KEY)
        return {
            "antigravity_ready": ready,
            "acp_alive": acp_alive,
            "connection_state": state,
            "status_detail": self._status_detail,
            "active_sessions": active_calls,
        }

    async def _send_ws(self, payload: dict[str, Any]):
        async with self._ws_lock:
            if self._ws is not None:
                await self._ws.send(json.dumps(payload, default=str))

    async def _push_status_update(self):
        if self._ws is None:
            return
        try:
            await self._send_ws({
                "type": "heartbeat",
                "bridge_id": self.settings.rp_bridge_id,
                **self.current_status_payload(),
            })
        except Exception:
            pass

    async def _ensure_standalone_acp(self) -> ManagedCallSession | None:
        if not self.settings.rp_enable_standby_acp:
            return None
        if not self.is_executable_present():
            self._acp_verified_ready = False
            self._connection_state = "antigravity_unavailable"
            self._status_detail = f"Executable '{self.settings.rp_agy_executable}' not found"
            return None

        async with self._standalone_lock:
            existing = self.sessions.get(STANDALONE_SESSION_KEY)
            if existing and existing.acp_client.is_alive:
                self._acp_verified_ready = True
                if self._ws is not None:
                    self._connection_state = "connected"
                    self._status_detail = "Persistent ACP session active"
                return existing

            if existing is not None:
                await existing.acp_client.close()
                self.sessions.pop(STANDALONE_SESSION_KEY, None)
                self.audit.record("standalone_acp_recovering")
                if self._ws is not None:
                    self._connection_state = "reconnecting"
                    self._status_detail = "Recovering Antigravity ACP session"
                    await self._push_status_update()

            try:
                ws_path = self.workspace_guard.validate_workspace(self.settings.rp_default_workspace)
            except Exception as exc:
                self._acp_verified_ready = False
                self._connection_state = "error"
                self._status_detail = f"Workspace invalid: {exc}"
                self.audit.record("standalone_workspace_error", error=str(exc))
                return None

            async def on_update(acp_sid: str, update: dict[str, Any]):
                await self._send_ws({
                    "type": "agent_update",
                    "call_id": STANDALONE_SESSION_KEY,
                    "acp_session_id": acp_sid,
                    "update": update,
                })

            async def on_permission(acp_sid: str, params: dict[str, Any]) -> dict[str, Any]:
                return await self._await_remote_permission(
                    STANDALONE_SESSION_KEY, acp_sid, params
                )

            client = AcpProcessClient(
                cwd=ws_path,
                workspace_guard=self.workspace_guard,
                audit=self.audit,
                executable=self.settings.rp_agy_executable,
                log_file=Path(self.settings.rp_acp_log_path),
                on_update=on_update,
                on_permission_request=on_permission,
            )
            try:
                await client.start()
                await client.initialize()
                acp_sid = await client.new_session(ws_path)
            except Exception as exc:
                await client.close()
                self._acp_verified_ready = False
                self._connection_state = "antigravity_unavailable"
                self._status_detail = f"ACP startup failed: {exc}"
                self.audit.record("standalone_acp_start_failed", error=str(exc))
                await self._push_status_update()
                return None

            sess = ManagedCallSession(
                call_id=STANDALONE_SESSION_KEY,
                workspace=ws_path,
                acp_client=client,
                acp_session_id=acp_sid,
                is_standalone=True,
            )
            self.sessions[STANDALONE_SESSION_KEY] = sess
            self._acp_verified_ready = True
            self._connection_state = "connected" if self._ws is not None else "connecting"
            self._status_detail = "Persistent ACP session active"
            self.audit.record(
                "standalone_acp_ready",
                acp_session_id=acp_sid,
                workspace=str(ws_path),
            )
            await self._push_status_update()
            return sess

    async def _health_monitor_loop(self):
        while not self._stop_event.is_set():
            try:
                await self._ensure_standalone_acp()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._connection_state = "error"
                self._status_detail = str(exc)
                self.audit.record("acp_health_monitor_error", error=str(exc))
            await asyncio.sleep(5.0)

    async def run_forever(self):
        """Maintain authenticated WebSocket connection and persistent ACP session."""
        if self.settings.rp_enable_standby_acp and (
            self._health_task is None or self._health_task.done()
        ):
            self._health_task = asyncio.create_task(self._health_monitor_loop())

        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                self._connection_state = "connecting" if backoff <= 1.0 else "reconnecting"
                await self._connect_and_serve()
                backoff = 1.0
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connection_state = "reconnecting"
                self._status_detail = f"Backend unreachable: {exc}"
                self.audit.record("bridge_connection_error", error=str(exc))
                if self._stop_event.is_set():
                    break
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)
        self._connection_state = "disconnected"

    async def stop(self):
        self._stop_event.set()
        self._connection_state = "disconnected"
        if self._health_task and not self._health_task.done():
            self._health_task.cancel()
            await asyncio.gather(self._health_task, return_exceptions=True)
        for call_id in list(self.sessions.keys()):
            await self._end_session(call_id, reason="bridge_shutdown")
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass

    async def _connect_and_serve(self):
        headers = {"x-bridge-secret": self.settings.rp_bridge_secret}
        async with websockets.connect(
            self.settings.rp_bridge_backend_ws_url,
            additional_headers=headers,
        ) as ws:
            self._ws = ws
            if self.is_antigravity_available():
                self._connection_state = "connected"
                self._status_detail = "Bridge & Antigravity ACP ready"
            elif not self.is_executable_present():
                self._connection_state = "antigravity_unavailable"
                self._status_detail = f"Executable '{self.settings.rp_agy_executable}' missing"
            else:
                self._connection_state = "connecting"
                self._status_detail = "Initializing Antigravity ACP"

            status_fields = self.current_status_payload()
            await self._send_ws({
                "type": "register",
                "bridge_id": self.settings.rp_bridge_id,
                "allowed_workspaces": self.allowed_workspaces,
                "default_workspace": str(Path(self.settings.rp_default_workspace).resolve()),
                **status_fields,
            })
            self.audit.record("bridge_connected", bridge_id=self.settings.rp_bridge_id)

            hb_task = asyncio.create_task(self._heartbeat_loop())
            try:
                async for raw in ws:
                    msg = json.loads(raw)
                    await self._handle_backend_message(msg)
            finally:
                hb_task.cancel()
                await asyncio.gather(hb_task, return_exceptions=True)
                self._ws = None
                if not self._stop_event.is_set():
                    self._connection_state = "reconnecting"

    async def _heartbeat_loop(self):
        while not self._stop_event.is_set():
            await asyncio.sleep(self.settings.rp_heartbeat_interval_seconds)
            await self._send_ws({
                "type": "heartbeat",
                "bridge_id": self.settings.rp_bridge_id,
                **self.current_status_payload(),
            })

    async def _handle_backend_message(self, msg: dict[str, Any]):
        msg_type = msg.get("type")
        call_id = str(msg.get("call_id", ""))

        if msg_type == "start_session":
            if call_id in self.sessions or call_id in self._starting_calls:
                self.audit.record("session_start_ignored_duplicate", call_id=call_id)
                return
            self._starting_calls.add(call_id)

            async def _run_start():
                try:
                    await self._start_session(
                        call_id,
                        msg.get("workspace"),
                        livekit_url=msg.get("livekit_url"),
                        agent_token=msg.get("agent_token"),
                        initial_greeting=msg.get("initial_greeting"),
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.audit.record("session_start_unhandled_error", call_id=call_id, error=str(exc))
                    await self._send_ws({
                        "type": "session_error",
                        "call_id": call_id,
                        "error": str(exc),
                    })
                finally:
                    self._starting_calls.discard(call_id)
                    self._session_tasks.pop(call_id, None)

            self._session_tasks[call_id] = asyncio.create_task(_run_start())
        elif msg_type == "prompt":
            await self._handle_prompt(call_id, str(msg.get("text", "")))
        elif msg_type == "standalone_prompt":
            await self._handle_standalone_prompt(
                task_id=str(msg.get("task_id", "")),
                text=str(msg.get("text", "")),
            )
        elif msg_type == "cancel":
            await self._handle_cancel(call_id)
        elif msg_type == "approval_decision":
            self._handle_approval_decision(
                call_id=call_id,
                approval_id=str(msg.get("approval_id", "")),
                decision=str(msg.get("decision", "reject")),
                option_id=msg.get("option_id"),
            )
        elif msg_type == "end_session":
            start_task = self._session_tasks.pop(call_id, None)
            if start_task and not start_task.done():
                start_task.cancel()
                await asyncio.gather(start_task, return_exceptions=True)
            self._starting_calls.discard(call_id)
            await self._end_session(call_id, reason=str(msg.get("reason", "ended")))
        elif msg_type == "outbound_call_declined":
            self.audit.record(
                "outbound_call_declined",
                call_id=call_id,
                reason=str(msg.get("reason", "declined_by_user")),
            )

    async def _start_session(
        self,
        call_id: str,
        requested_workspace: str | None,
        *,
        livekit_url: str | None = None,
        agent_token: str | None = None,
        initial_greeting: str | None = None,
    ):
        try:
            target = requested_workspace or self.settings.rp_default_workspace
            ws_path = self.workspace_guard.validate_workspace(target)
        except Exception as exc:
            self.audit.record("session_start_rejected", call_id=call_id, error=str(exc))
            await self._send_ws({
                "type": "session_error",
                "call_id": call_id,
                "error": str(exc),
            })
            return

        async def on_update(acp_sid: str, update: dict[str, Any]):
            sess = self.sessions.get(call_id)
            if sess:
                su = update.get("sessionUpdate")
                if su == "agent_message_chunk" and sess.active_text_cb:
                    content = update.get("content", {})
                    txt = content.get("text", "") if isinstance(content, dict) else ""
                    if txt:
                        await sess.active_text_cb(txt)
                elif su in ("tool_call", "tool_call_update") and sess.active_tool_cb:
                    await sess.active_tool_cb(update)

            await self._send_ws({
                "type": "agent_update",
                "call_id": call_id,
                "acp_session_id": acp_sid,
                "update": update,
            })

        async def on_permission(acp_sid: str, params: dict[str, Any]) -> dict[str, Any]:
            return await self._await_remote_permission(call_id, acp_sid, params)

        client = AcpProcessClient(
            cwd=ws_path,
            workspace_guard=self.workspace_guard,
            audit=self.audit,
            executable=self.settings.rp_agy_executable,
            log_file=Path(self.settings.rp_acp_log_path),
            on_update=on_update,
            on_permission_request=on_permission,
        )
        try:
            await client.start()
            await client.initialize()
            acp_sid = await client.new_session(ws_path)
        except Exception as exc:
            await client.close()
            self.audit.record("acp_start_failed", call_id=call_id, error=str(exc))
            await self._send_ws({
                "type": "session_error",
                "call_id": call_id,
                "error": f"Failed to start Antigravity ACP: {exc}",
            })
            return

        sess = ManagedCallSession(
            call_id=call_id,
            workspace=ws_path,
            acp_client=client,
            acp_session_id=acp_sid,
        )
        self.sessions[call_id] = sess

        if self.settings.rp_enable_voice_agent and livekit_url and agent_token:
            from voice_agent.session_runner import VoiceCallRunner

            runner = VoiceCallRunner(
                call_id=call_id,
                livekit_url=livekit_url,
                agent_token=agent_token,
                transport=self,
                initial_greeting=initial_greeting,
                on_remote_cancel=self._handle_cancel,
            )
            sess.voice_runner = runner
            try:
                await runner.start()
            except Exception as exc:
                self.audit.record("voice_runner_error", call_id=call_id, error=str(exc))

        self.audit.record(
            "session_started",
            call_id=call_id,
            acp_session_id=acp_sid,
            workspace=str(ws_path),
        )
        await self._send_ws({
            "type": "session_ready",
            "call_id": call_id,
            "acp_session_id": acp_sid,
            "workspace": str(ws_path),
        })

    async def _await_remote_permission(
        self,
        call_id: str,
        acp_session_id: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        sess = self.sessions.get(call_id)
        if not sess:
            return {"outcome": {"outcome": "cancelled"}}

        approval_id = str(uuid4())
        tool_call = params.get("toolCall", {})
        options = params.get("options", [])
        locations = [
            str(loc.get("path"))
            for loc in tool_call.get("locations", [])
            if isinstance(loc, dict) and loc.get("path")
        ]
        raw_input = redact_value(tool_call.get("rawInput") or tool_call.get("args") or {})
        tool_name = str(tool_call.get("name") or "")
        title = redact_text(str(tool_call.get("title") or tool_name or "Tool Permission"))
        kind = str(tool_call.get("kind") or "")
        risk_level, requires_confirmation, command_or_path, explanation = classify_approval_risk(
            tool_name=tool_name,
            title=title,
            kind=kind,
            locations=locations,
            raw_input=raw_input,
        )
        source = "standalone" if sess.is_standalone else "call"
        workspace_str = str(sess.workspace)

        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        sess.pending_approvals[approval_id] = fut

        self.audit.record(
            "approval_requested",
            approval_id=approval_id,
            call_id=call_id,
            source=source,
            acp_session_id=acp_session_id,
            tool_name=tool_name,
            title=title,
            risk_level=risk_level.value,
            workspace=workspace_str,
            locations=locations,
        )
        await self._send_ws({
            "type": "approval_request",
            "approval_id": approval_id,
            "call_id": call_id,
            "source": source,
            "workspace": workspace_str,
            "command_or_path": redact_text(command_or_path or ""),
            "explanation": explanation,
            "risk_level": risk_level.value,
            "requires_confirmation": requires_confirmation,
            "tool_name": tool_name,
            "title": title,
            "kind": kind,
            "locations": locations,
            "raw_input": raw_input,
            "options": options,
        })
        if sess.voice_runner is not None:
            await sess.voice_runner.publish_data_event(
                "approval_request",
                {
                    "approval_id": approval_id,
                    "call_id": call_id,
                    "source": source,
                    "workspace": workspace_str,
                    "command_or_path": redact_text(command_or_path or ""),
                    "explanation": explanation,
                    "risk_level": risk_level.value,
                    "requires_confirmation": requires_confirmation,
                    "tool_name": tool_name,
                    "title": title,
                    "kind": kind,
                    "locations": locations,
                    "raw_input": raw_input,
                    "options": options,
                },
            )

        try:
            decision_payload = await asyncio.wait_for(
                fut, timeout=self.settings.rp_approval_timeout_seconds
            )
            decision = decision_payload.get("decision", "reject")
            resolved_status = (
                "cancelled"
                if decision_payload.get("cancelled")
                else ("approved" if decision == "approve" else "rejected")
            )
            option_id = decision_payload.get("option_id") or pick_runtime_option_id(
                options, "approve" if decision == "approve" else "reject"
            )
            self.audit.record(
                "approval_decided",
                approval_id=approval_id,
                call_id=call_id,
                decision=decision,
                status=resolved_status,
                option_id=option_id,
            )
            if sess.voice_runner is not None:
                await sess.voice_runner.publish_data_event(
                    "approval_resolved",
                    {"approval_id": approval_id, "status": resolved_status},
                )
            if option_id:
                return {"outcome": {"outcome": "selected", "optionId": option_id}}
            return {"outcome": {"outcome": "cancelled"}}
        except asyncio.TimeoutError:
            self.audit.record("approval_timeout", approval_id=approval_id, call_id=call_id)
            if sess.voice_runner is not None:
                await sess.voice_runner.publish_data_event(
                    "approval_resolved",
                    {"approval_id": approval_id, "status": "expired"},
                )
            reject_id = pick_runtime_option_id(options, "reject")
            if reject_id:
                return {"outcome": {"outcome": "selected", "optionId": reject_id}}
            return {"outcome": {"outcome": "cancelled"}}
        finally:
            sess.pending_approvals.pop(approval_id, None)

    def _handle_approval_decision(
        self,
        *,
        call_id: str,
        approval_id: str,
        decision: str,
        option_id: str | None,
    ):
        sess = self.sessions.get(call_id)
        if not sess:
            for candidate in self.sessions.values():
                if approval_id in candidate.pending_approvals:
                    sess = candidate
                    break
        if not sess:
            return
        fut = sess.pending_approvals.get(approval_id)
        if fut and not fut.done():
            fut.set_result({"decision": decision, "option_id": option_id})

    async def _handle_standalone_prompt(self, *, task_id: str, text: str):
        sess = await self._ensure_standalone_acp()
        if not sess:
            await self._send_ws({
                "type": "standalone_result",
                "call_id": STANDALONE_SESSION_KEY,
                "task_id": task_id,
                "error": "Persistent Antigravity ACP session is unavailable.",
            })
            return

        async def run_standalone():
            async with sess.turn_lock:
                self.audit.record(
                    "standalone_prompt_received",
                    task_id=task_id,
                    text_length=len(text),
                )
                try:
                    res = await sess.acp_client.prompt(sess.acp_session_id, text)
                    await self._send_ws({
                        "type": "standalone_result",
                        "call_id": STANDALONE_SESSION_KEY,
                        "task_id": task_id,
                        "result": res,
                    })
                except Exception as exc:
                    self.audit.record(
                        "standalone_prompt_error",
                        task_id=task_id,
                        error=str(exc),
                    )
                    await self._send_ws({
                        "type": "standalone_result",
                        "call_id": STANDALONE_SESSION_KEY,
                        "task_id": task_id,
                        "error": str(exc),
                    })

        sess.prompt_task = asyncio.create_task(run_standalone())

    async def _handle_prompt(self, call_id: str, text: str):
        sess = self.sessions.get(call_id)
        if not sess:
            await self._send_ws({
                "type": "session_error",
                "call_id": call_id,
                "error": "No active ACP session for this call.",
            })
            return

        # Recover automatically if the ACP subprocess crashed
        if not sess.acp_client.is_alive:
            self.audit.record("acp_crash_recovery", call_id=call_id)
            await sess.acp_client.close()
            await sess.acp_client.start()
            await sess.acp_client.initialize()
            sess.acp_session_id = await sess.acp_client.new_session(sess.workspace)

        async def run_turn():
            self.audit.record("prompt_received", call_id=call_id, text_length=len(text))
            try:
                res = await sess.acp_client.prompt(sess.acp_session_id, text)
                await self._send_ws({
                    "type": "prompt_result",
                    "call_id": call_id,
                    "result": res,
                })
            except Exception as exc:
                self.audit.record("prompt_error", call_id=call_id, error=str(exc))
                await self._send_ws({
                    "type": "prompt_result",
                    "call_id": call_id,
                    "error": str(exc),
                })

        sess.prompt_task = asyncio.create_task(run_turn())

    async def run_turn_streaming(
        self,
        call_id: str,
        prompt_text: str,
        on_text_delta: Callable[[str], Awaitable[None]],
        on_tool_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        """Run a streaming Antigravity ACP turn for VoiceCallRunner / AntigravityLLM."""
        sess = self.sessions.get(call_id)
        if not sess:
            raise RuntimeError("No active ACP session for this call.")

        async with sess.turn_lock:
            if not sess.acp_client.is_alive:
                self.audit.record("acp_crash_recovery", call_id=call_id)
                await sess.acp_client.close()
                await sess.acp_client.start()
                await sess.acp_client.initialize()
                sess.acp_session_id = await sess.acp_client.new_session(sess.workspace)

            sess.active_text_cb = on_text_delta
            sess.active_tool_cb = on_tool_event
            self.audit.record("prompt_received", call_id=call_id, text_length=len(prompt_text))
            try:
                for attempt in range(15):
                    try:
                        return await sess.acp_client.prompt(sess.acp_session_id, prompt_text)
                    except RuntimeError as exc:
                        if "being cancelled" in str(exc) and attempt < 14:
                            await asyncio.sleep(0.3)
                            continue
                        raise
                raise RuntimeError("ACP prompt retry exhausted while waiting for cancel.")
            finally:
                sess.active_text_cb = None
                sess.active_tool_cb = None

    async def cancel_turn(self, call_id: str) -> None:
        """Cancel the active ACP turn (e.g. on voice interruption)."""
        await self._handle_cancel(call_id)

    async def _handle_cancel(self, call_id: str):
        sess = self.sessions.get(call_id)
        if not sess:
            return
        self.audit.record("task_cancelled", call_id=call_id)
        for fut in sess.pending_approvals.values():
            if not fut.done():
                fut.set_result({"decision": "reject", "option_id": None, "cancelled": True})
        await sess.acp_client.cancel(sess.acp_session_id)

    async def _end_session(self, call_id: str, reason: str = "ended"):
        sess = self.sessions.pop(call_id, None)
        if not sess:
            return
        for fut in sess.pending_approvals.values():
            if not fut.done():
                fut.set_result({"decision": "reject", "option_id": None})
        if sess.prompt_task and not sess.prompt_task.done():
            sess.prompt_task.cancel()
        if sess.voice_runner is not None:
            await sess.voice_runner.close()
        await sess.acp_client.close()
        self.audit.record("session_ended", call_id=call_id, reason=reason)


async def main():
    settings = get_bridge_settings()
    lock = SingleInstanceLock(settings.rp_bridge_pid_file)
    if not lock.acquire():
        print("RP CALL PC Bridge is already running (singleton lock held); exiting.")
        return

    service = PcBridgeService(settings)
    try:
        await service.run_forever()
    finally:
        try:
            await service.stop()
        finally:
            lock.release()


if __name__ == "__main__":
    asyncio.run(main())
