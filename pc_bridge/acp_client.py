"""Robust async JSON-RPC 2.0 client for `agy acp --stdio`."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

from .audit import AuditLogger
from .workspace_guard import WorkspaceGuard

UpdateCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
PermissionCallback = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def pick_runtime_option_id(options: list[dict[str, Any]], decision: str) -> str | None:
    """Inspect runtime ACP option IDs rather than hardcoding assumed IDs."""
    target_kinds = (
        ("allow_once", "allow")
        if decision == "approve"
        else ("reject_once", "reject", "deny")
    )
    for kind in target_kinds:
        for opt in options:
            if opt.get("kind") == kind and opt.get("optionId"):
                return str(opt["optionId"])
    for opt in options:
        kind = str(opt.get("kind", ""))
        if decision == "approve" and "allow" in kind and opt.get("optionId"):
            return str(opt["optionId"])
        if decision == "reject" and ("reject" in kind or "deny" in kind) and opt.get("optionId"):
            return str(opt["optionId"])
    return None


class AcpProcessClient:
    """Manages a single `agy acp --stdio` subprocess and its JSON-RPC stream."""

    def __init__(
        self,
        *,
        cwd: Path,
        workspace_guard: WorkspaceGuard,
        audit: AuditLogger,
        executable: str = "agy",
        log_file: Path | None = None,
        on_update: UpdateCallback | None = None,
        on_permission_request: PermissionCallback | None = None,
    ):
        self.cwd = cwd
        self.workspace_guard = workspace_guard
        self.audit = audit
        self.executable = executable
        self.log_file = log_file
        self.on_update = on_update
        self.on_permission_request = on_permission_request

        self.proc: asyncio.subprocess.Process | None = None
        self._next_id = 1
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()

    @property
    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self):
        cmd = [self.executable, "acp", "--stdio"]
        if self.log_file:
            cmd.extend(["--log-file", str(self.log_file)])

        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.cwd),
            limit=16 * 1024 * 1024,
        )
        self._reader_task = asyncio.create_task(self._read_stdout())
        self._stderr_task = asyncio.create_task(self._read_stderr())

    async def _read_stderr(self):
        assert self.proc and self.proc.stderr
        while True:
            line = await self.proc.stderr.readline()
            if not line:
                break
            txt = line.decode("utf-8", errors="replace").rstrip()
            if txt:
                print(f"[ACP stderr] {txt}", file=sys.stderr)

    async def _read_stdout(self):
        assert self.proc and self.proc.stdout
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    break
                raw = line.decode("utf-8", errors="replace").strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                if "id" in msg and ("result" in msg or "error" in msg) and "method" not in msg:
                    fut = self._pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                    continue

                if "id" in msg and "method" in msg:
                    asyncio.create_task(self._handle_inbound_request(msg))
                    continue

                if msg.get("method") == "session/update" and self.on_update:
                    params = msg.get("params", {})
                    session_id = str(params.get("sessionId", ""))
                    update = params.get("update", {})
                    await self.on_update(session_id, update)
        finally:
            # Fail any in-flight requests if the subprocess exits unexpectedly
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("ACP subprocess exited unexpectedly."))
            self._pending.clear()

    async def _handle_inbound_request(self, msg: dict[str, Any]):
        method = msg.get("method")
        req_id = msg["id"]
        if method != "session/request_permission":
            await self._send_raw({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unsupported client method: {method}"},
            })
            return

        params = msg.get("params", {})
        session_id = str(params.get("sessionId", ""))
        tool_call = params.get("toolCall", {})
        raw_input = tool_call.get("rawInput") or tool_call.get("args") or {}
        locations = [
            str(loc.get("path"))
            for loc in tool_call.get("locations", [])
            if isinstance(loc, dict) and loc.get("path")
        ]
        options = params.get("options", [])

        allowed, reason = self.workspace_guard.check_tool_paths(locations, raw_input)
        if not allowed:
            self.audit.record(
                "workspace_violation",
                session_id=session_id,
                tool_name=tool_call.get("name"),
                locations=locations,
                reason=reason,
            )
            reject_id = pick_runtime_option_id(options, "reject")
            outcome = (
                {"outcome": "selected", "optionId": reject_id}
                if reject_id
                else {"outcome": "cancelled"}
            )
            await self._send_raw({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"outcome": outcome},
            })
            return

        if self.on_permission_request:
            result = await self.on_permission_request(session_id, params)
        else:
            result = {"outcome": {"outcome": "cancelled"}}

        await self._send_raw({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": result,
        })

    async def _send_raw(self, payload: dict[str, Any]):
        if not self.proc or not self.proc.stdin or self.proc.returncode is not None:
            raise RuntimeError("ACP process is not running.")
        data = (json.dumps(payload) + "\n").encode("utf-8")
        async with self._write_lock:
            self.proc.stdin.write(data)
            await self.proc.stdin.drain()

    async def request(
        self,
        method: str,
        params: dict[str, Any],
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        try:
            await self._send_raw({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params,
            })
            res = await asyncio.wait_for(fut, timeout=timeout)
            if "error" in res:
                raise RuntimeError(f"ACP error on {method}: {res['error']}")
            return res.get("result", {})
        finally:
            self._pending.pop(req_id, None)

    async def notify(self, method: str, params: dict[str, Any]):
        await self._send_raw({
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        })

    async def initialize(self) -> dict[str, Any]:
        return await self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
                "clientInfo": {
                    "name": "rp-call-pc-bridge",
                    "title": "RP Call Windows PC Bridge",
                    "version": "0.2.0",
                },
            },
            timeout=30.0,
        )

    async def new_session(self, cwd: Path) -> str:
        res = await self.request(
            "session/new",
            {"cwd": str(cwd), "mcpServers": []},
            timeout=30.0,
        )
        return str(res["sessionId"])

    async def prompt(self, session_id: str, text: str, timeout: float = 180.0) -> dict[str, Any]:
        return await self.request(
            "session/prompt",
            {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": text}],
            },
            timeout=timeout,
        )

    async def cancel(self, session_id: str):
        if self.is_alive:
            await self.notify("session/cancel", {"sessionId": session_id})

    async def close(self):
        if self.proc and self.proc.returncode is None:
            if self.proc.stdin:
                try:
                    self.proc.stdin.close()
                except Exception:
                    pass
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self.proc.terminate()
                try:
                    await asyncio.wait_for(self.proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    self.proc.kill()
                    await self.proc.wait()
        for task in (self._reader_task, self._stderr_task):
            if task and not task.done():
                task.cancel()
