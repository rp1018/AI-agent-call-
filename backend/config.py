"""Backend configuration loaded from environment variables."""

from functools import lru_cache
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BackendSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    rp_backend_host: str = "127.0.0.1"
    rp_backend_port: int = 8000
    rp_client_bearer_token: str
    rp_bridge_secret: str
    rp_allow_remote_prompt: bool = False

    livekit_url: str = "wss://localhost:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: str

    bridge_heartbeat_ttl_seconds: int = 20
    livekit_token_ttl_seconds: int = 3600
    approval_ttl_seconds: int = 90
    outbound_call_ttl_seconds: int = 45
    firebase_credentials_path: str | None = None
    rp_audit_log_dir: str = "./audit_logs"

    @model_validator(mode="after")
    def _validate_secrets(self) -> "BackendSettings":
        client_tok = self.rp_client_bearer_token.strip()
        if "change-me" in client_tok.lower() or len(client_tok) < 32:
            raise ValueError(
                "rp_client_bearer_token must not contain 'change-me' and must be at least 32 characters."
            )

        bridge_sec = self.rp_bridge_secret.strip()
        if "change-me" in bridge_sec.lower() or len(bridge_sec) < 32:
            raise ValueError(
                "rp_bridge_secret must not contain 'change-me' and must be at least 32 characters."
            )

        lk_secret = self.livekit_api_secret.strip()
        if (
            lk_secret.lower().startswith("devsecret-")
            or "change-me" in lk_secret.lower()
            or len(lk_secret) < 32
        ):
            raise ValueError(
                "livekit_api_secret must not use the 'devsecret-' default or 'change-me' and must be at least 32 characters."
            )
        return self


@lru_cache
def get_settings() -> BackendSettings:
    return BackendSettings()
