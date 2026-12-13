"""Configuration for the Windows PC Bridge."""

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class BridgeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    rp_bridge_id: str = "win-pc-primary"
    rp_bridge_secret: str = "dev-bridge-secret-change-me"
    rp_bridge_backend_ws_url: str = "ws://127.0.0.1:8000/ws/bridge"

    rp_allowed_workspaces: str = r"D:\RP\RP test project\rp call\poc\disposable_ws"
    rp_default_workspace: str = r"D:\RP\RP test project\rp call\poc\disposable_ws"

    rp_approval_timeout_seconds: int = 90
    rp_heartbeat_interval_seconds: int = 5
    rp_enable_voice_agent: bool = False
    rp_enable_standby_acp: bool = True
    rp_agy_executable: str = "agy"
    rp_audit_log_dir: str = r"D:\RP\RP test project\rp call\audit_logs"
    rp_acp_log_path: str = r"D:\RP\RP test project\rp call\acp_bridge.log"
    rp_bridge_pid_file: str = r"D:\RP\RP test project\rp call\audit_logs\pc_bridge.pid"

    def parsed_allowed_workspaces(self) -> list[str]:
        raw = self.rp_allowed_workspaces.replace(";", ",")
        return [
            str(Path(p.strip()).resolve())
            for p in raw.split(",")
            if p.strip()
        ]


@lru_cache
def get_bridge_settings() -> BridgeSettings:
    return BridgeSettings()
