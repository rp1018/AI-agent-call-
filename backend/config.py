"""Backend configuration loaded from environment variables."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class BackendSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    rp_backend_host: str = "127.0.0.1"
    rp_backend_port: int = 8000
    rp_client_bearer_token: str = "dev-client-token-change-me"
    rp_bridge_secret: str = "dev-bridge-secret-change-me"

    livekit_url: str = "wss://localhost:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: str = "devsecret-minimum-32-chars-for-hs256"

    bridge_heartbeat_ttl_seconds: int = 20
    livekit_token_ttl_seconds: int = 3600
    approval_ttl_seconds: int = 90
    outbound_call_ttl_seconds: int = 45
    firebase_credentials_path: str | None = None
    rp_audit_log_dir: str = r"D:\RP\RP test project\rp call\audit_logs"


@lru_cache
def get_settings() -> BackendSettings:
    return BackendSettings()
