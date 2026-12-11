"""Workspace boundary enforcement for Antigravity ACP sessions and tool calls."""

from __future__ import annotations

from pathlib import Path
from typing import Any

PATH_ARG_KEYS = (
    "Path",
    "path",
    "TargetFile",
    "target_file",
    "DirectoryPath",
    "SearchPath",
    "cwd",
)


class WorkspaceGuard:
    def __init__(self, allowed_workspaces: list[str | Path]):
        self.allowed_roots = [Path(p).resolve() for p in allowed_workspaces]

    def is_path_allowed(self, candidate: str | Path) -> bool:
        try:
            resolved = Path(candidate).resolve()
        except (OSError, ValueError):
            return False
        return any(
            resolved == root or resolved.is_relative_to(root)
            for root in self.allowed_roots
        )

    def validate_workspace(self, workspace: str | Path) -> Path:
        resolved = Path(workspace).resolve()
        if not self.is_path_allowed(resolved):
            raise PermissionError(
                f"Workspace '{resolved}' is outside approved workspaces."
            )
        if not resolved.exists() or not resolved.is_dir():
            raise FileNotFoundError(f"Workspace directory does not exist: {resolved}")
        return resolved

    def check_tool_paths(
        self,
        locations: list[str],
        raw_input: dict[str, Any],
    ) -> tuple[bool, str | None]:
        """Verify all referenced paths stay inside approved workspaces."""
        candidates: list[str] = list(locations)
        for key in PATH_ARG_KEYS:
            val = raw_input.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())

        for item in candidates:
            if not self.is_path_allowed(item):
                return (
                    False,
                    f"Blocked out-of-workspace path: '{item}'",
                )

        cmd = raw_input.get("CommandLine") or raw_input.get("command")
        if isinstance(cmd, str) and cmd.strip():
            # Block explicit parent traversal or Windows system directory references
            lowered = cmd.lower()
            if ".." in cmd or r"c:\windows" in lowered or r"c:\users" in lowered:
                # Allow if it explicitly references an allowed workspace root
                if not any(str(root).lower() in lowered for root in self.allowed_roots):
                    return (
                        False,
                        "Blocked command referencing paths outside approved workspaces.",
                    )
        return True, None
