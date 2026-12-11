"""Unit tests for workspace boundary enforcement."""

from pathlib import Path
import pytest

from pc_bridge.workspace_guard import WorkspaceGuard


def test_workspace_guard_allows_inside_and_blocks_outside(tmp_path: Path):
    ws = tmp_path / "approved_ws"
    ws.mkdir()
    sub = ws / "src"
    sub.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    guard = WorkspaceGuard([ws])

    assert guard.validate_workspace(ws) == ws.resolve()
    assert guard.is_path_allowed(sub / "main.py") is True
    assert guard.is_path_allowed(outside / "secret.txt") is False

    # Traversal attempt
    traversal = ws / ".." / "outside" / "secret.txt"
    assert guard.is_path_allowed(traversal) is False

    with pytest.raises(PermissionError):
        guard.validate_workspace(outside)


def test_check_tool_paths_blocks_out_of_workspace_args(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    guard = WorkspaceGuard([ws])

    ok, err = guard.check_tool_paths([str(ws / "a.txt")], {"Path": str(ws / "b.txt")})
    assert ok is True
    assert err is None

    ok2, err2 = guard.check_tool_paths([], {"TargetFile": r"C:\Windows\System32\drivers\etc\hosts"})
    assert ok2 is False
    assert "Blocked out-of-workspace path" in (err2 or "")
