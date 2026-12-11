"""Phase 5 tests: Tool discovery, terminal approval, timeout, cancel-during-approval, redaction, and workspace guard."""

import asyncio
import json
from pathlib import Path

import pytest

from pc_bridge.acp_client import AcpProcessClient
from pc_bridge.audit import AuditLogger
from pc_bridge.bridge import PcBridgeService
from pc_bridge.config import BridgeSettings
from pc_bridge.redaction import redact_text, redact_value
from pc_bridge.workspace_guard import WorkspaceGuard

DISPOSABLE_WS = Path(r"D:\RP\RP test project\rp call\poc\disposable_ws")


def test_secret_redaction_and_audit_log_integrity(tmp_path: Path):
    raw = "Authorization: Bearer super_secret_token_123 and sk-abcdefghijklmno and LIVEKIT_API_SECRET=mysecret"
    redacted = redact_text(raw)
    assert "super_secret_token_123" not in redacted
    assert "sk-abcdefghijklmno" not in redacted
    assert "mysecret" not in redacted
    assert "[REDACTED]" in redacted

    audit = AuditLogger(tmp_path / "audit")
    entry = audit.record(
        "tool_call",
        token="raw-token-value",
        args={"CommandLine": "echo AIzaSyDummySecretKeyValue1234567890"},
    )
    assert entry["token"] == "[REDACTED]"
    assert "AIzaSyDummySecretKeyValue1234567890" not in json.dumps(entry)

    lines = (tmp_path / "audit" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "raw-token-value" not in lines[0]


def test_workspace_guard_blocks_traversal_commands(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    guard = WorkspaceGuard([ws])

    ok, err = guard.check_tool_paths([], {"CommandLine": r"type C:\Windows\win.ini"})
    assert ok is False
    assert "Blocked command" in (err or "")

    ok2, err2 = guard.check_tool_paths([], {"CommandLine": "python -m pytest"})
    assert ok2 is True
    assert err2 is None


@pytest.mark.asyncio
async def test_acp_client_blocks_out_of_workspace_permission_without_prompting(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    guard = WorkspaceGuard([ws])
    audit = AuditLogger(tmp_path / "audit")
    prompted = False

    async def on_perm(_sid: str, _params: dict):
        nonlocal prompted
        prompted = True
        return {"outcome": {"outcome": "cancelled"}}

    client = AcpProcessClient(
        cwd=ws,
        workspace_guard=guard,
        audit=audit,
        on_permission_request=on_perm,
    )
    sent: list[dict] = []

    async def fake_send(payload: dict):
        sent.append(payload)

    client._send_raw = fake_send  # type: ignore[method-assign]
    await client._handle_inbound_request({
        "jsonrpc": "2.0",
        "id": 99,
        "method": "session/request_permission",
        "params": {
            "sessionId": "s1",
            "toolCall": {
                "name": "write_file",
                "locations": [{"path": r"C:\Windows\Temp\evil.txt"}],
                "rawInput": {"Path": r"C:\Windows\Temp\evil.txt"},
            },
            "options": [
                {"optionId": "allow_1", "kind": "allow_once", "name": "Allow"},
                {"optionId": "deny_1", "kind": "reject_once", "name": "Deny"},
            ],
        },
    })

    assert prompted is False
    assert sent[0]["result"]["outcome"] == {"outcome": "selected", "optionId": "deny_1"}
    audit_txt = (tmp_path / "audit" / "audit.jsonl").read_text(encoding="utf-8")
    assert "workspace_violation" in audit_txt


@pytest.mark.asyncio
async def test_approval_timeout_and_cancel_during_pending_approval(tmp_path: Path):
    # 1. Timeout test
    cfg_timeout = BridgeSettings(
        rp_allowed_workspaces=str(DISPOSABLE_WS),
        rp_default_workspace=str(DISPOSABLE_WS),
        rp_approval_timeout_seconds=1,
        rp_audit_log_dir=str(tmp_path / "audit_timeout"),
    )
    bridge1 = PcBridgeService(cfg_timeout)
    from pc_bridge.bridge import ManagedCallSession

    class DummyAcp:
        is_alive = True
        async def cancel(self, _sid): pass
        async def close(self): pass

    bridge1.sessions["c-timeout"] = ManagedCallSession(
        call_id="c-timeout",
        workspace=DISPOSABLE_WS,
        acp_client=DummyAcp(),  # type: ignore[arg-type]
        acp_session_id="s-timeout",
    )
    res_timeout = await bridge1._await_remote_permission(
        "c-timeout",
        "s-timeout",
        {
            "toolCall": {"name": "run_command", "title": "Echo test", "kind": "execute"},
            "options": [
                {"optionId": "opt_allow", "kind": "allow_once", "name": "Allow"},
                {"optionId": "opt_deny", "kind": "reject_once", "name": "Deny"},
            ],
        },
    )
    assert res_timeout == {"outcome": {"outcome": "selected", "optionId": "opt_deny"}}
    assert "approval_timeout" in (tmp_path / "audit_timeout" / "audit.jsonl").read_text(encoding="utf-8")

    # 2. Cancel during pending approval
    cfg_cancel = BridgeSettings(
        rp_allowed_workspaces=str(DISPOSABLE_WS),
        rp_default_workspace=str(DISPOSABLE_WS),
        rp_approval_timeout_seconds=30,
        rp_audit_log_dir=str(tmp_path / "audit_cancel"),
    )
    bridge2 = PcBridgeService(cfg_cancel)
    cancelled_called = False

    class DummyAcpCancel:
        is_alive = True
        async def cancel(self, _sid):
            nonlocal cancelled_called
            cancelled_called = True
        async def close(self): pass

    bridge2.sessions["c-cancel"] = ManagedCallSession(
        call_id="c-cancel",
        workspace=DISPOSABLE_WS,
        acp_client=DummyAcpCancel(),  # type: ignore[arg-type]
        acp_session_id="s-cancel",
    )

    perm_task = asyncio.create_task(
        bridge2._await_remote_permission(
            "c-cancel",
            "s-cancel",
            {
                "toolCall": {"name": "write_file", "title": "Write x.txt", "kind": "edit"},
                "options": [
                    {"optionId": "opt_allow", "kind": "allow_once", "name": "Allow"},
                    {"optionId": "opt_deny", "kind": "reject_once", "name": "Deny"},
                ],
            },
        )
    )
    await asyncio.sleep(0.1)
    await bridge2._handle_cancel("c-cancel")
    res_cancel = await perm_task
    assert cancelled_called is True
    assert res_cancel == {"outcome": {"outcome": "selected", "optionId": "opt_deny"}}
    audit_cancel_txt = (tmp_path / "audit_cancel" / "audit.jsonl").read_text(encoding="utf-8")
    assert "task_cancelled" in audit_cancel_txt


@pytest.mark.asyncio
async def test_real_acp_terminal_command_approval(tmp_path: Path):
    """Verify real `agy acp --stdio` triggers session/request_permission for run_command."""
    audit = AuditLogger(tmp_path / "audit_term")
    guard = WorkspaceGuard([DISPOSABLE_WS])
    perm_requests: list[dict] = []
    updates: list[dict] = []

    async def on_upd(_sid: str, upd: dict):
        updates.append(upd)

    async def on_perm(_sid: str, params: dict):
        perm_requests.append(params)
        # Approve explicitly using runtime allow_once optionId
        opts = params.get("options", [])
        allow_id = next(o["optionId"] for o in opts if o.get("kind") == "allow_once")
        return {"outcome": {"outcome": "selected", "optionId": allow_id}}

    client = AcpProcessClient(
        cwd=DISPOSABLE_WS,
        workspace_guard=guard,
        audit=audit,
        log_file=tmp_path / "acp_term.log",
        on_update=on_upd,
        on_permission_request=on_perm,
    )
    try:
        await client.start()
        await client.initialize()
        sid = await client.new_session(DISPOSABLE_WS)
        res = await client.prompt(
            sid,
            "Use run_command to run `echo TERMINAL_ACP_OK` in this workspace and tell me the output in one sentence.",
        )
        assert res["stopReason"] == "end_turn"
        assert len(perm_requests) >= 1
        tool_name = perm_requests[0]["toolCall"]["name"]
        assert tool_name == "run_command"
        reply = "".join(
            u.get("content", {}).get("text", "")
            for u in updates
            if u.get("sessionUpdate") == "agent_message_chunk"
        )
        assert "TERMINAL_ACP_OK" in reply
    finally:
        await client.close()
