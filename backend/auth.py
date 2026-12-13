"""Authentication helpers for client REST requests and PC bridge WebSocket."""

import hmac
import time
from collections import defaultdict, deque
from fastapi import Depends, Header, HTTPException, status

from .config import BackendSettings, get_settings


class AuthRateLimiter:
    """In-memory sliding-window rate limiter for failed authentication attempts."""

    def __init__(self, max_failures: int = 10, window_seconds: float = 60.0):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, ip: str, now: float) -> deque[float]:
        dq = self._failures[ip]
        cutoff = now - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()
        return dq

    def is_limited(self, ip: str) -> bool:
        now = time.monotonic()
        dq = self._prune(ip, now)
        return len(dq) >= self.max_failures

    def record_failure(self, ip: str) -> bool:
        now = time.monotonic()
        dq = self._prune(ip, now)
        dq.append(now)
        return len(dq) >= self.max_failures


def _constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


async def require_client_auth(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_device_id: str | None = Header(default=None),
    settings: BackendSettings = Depends(get_settings),
) -> dict[str, str]:
    """Validate Bearer token for Android/client REST calls."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header.",
        )

    token = authorization.removeprefix("Bearer ").strip()
    if not token or not _constant_time_equals(token, settings.rp_client_bearer_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token.",
        )

    return {
        "user_id": (x_user_id or "default-user").strip(),
        "device_id": (x_device_id or "").strip(),
    }


def verify_bridge_token(token: str | None, settings: BackendSettings) -> bool:
    """Validate shared secret presented by the Windows PC bridge."""
    if not token:
        return False
    return _constant_time_equals(token.strip(), settings.rp_bridge_secret)


def verify_client_token(token: str | None, settings: BackendSettings) -> bool:
    """Validate Bearer token presented by an Android/client WebSocket."""
    if not token:
        return False
    raw = token.strip()
    if raw.startswith("Bearer "):
        raw = raw.removeprefix("Bearer ").strip()
    if not raw:
        return False
    return _constant_time_equals(raw, settings.rp_client_bearer_token)


async def require_bridge_or_client_auth(
    authorization: str | None = Header(default=None),
    x_bridge_secret: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_device_id: str | None = Header(default=None),
    settings: BackendSettings = Depends(get_settings),
) -> dict[str, str]:
    """Allow authenticated PC bridge (x-bridge-secret) or authenticated client (Bearer)."""
    if x_bridge_secret and verify_bridge_token(x_bridge_secret, settings):
        return {
            "actor": "pc_bridge",
            "user_id": (x_user_id or "pc-bridge").strip(),
            "device_id": (x_device_id or "").strip(),
        }
    if authorization and authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
        if token and _constant_time_equals(token, settings.rp_client_bearer_token):
            return {
                "actor": "client",
                "user_id": (x_user_id or "default-user").strip(),
                "device_id": (x_device_id or "").strip(),
            }
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing or invalid bridge/client credentials.",
    )
