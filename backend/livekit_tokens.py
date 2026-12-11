"""Short-lived LiveKit access token generator (HS256 JWT)."""

import time
import jwt


def create_livekit_token(
    *,
    api_key: str,
    api_secret: str,
    identity: str,
    room_name: str,
    name: str | None = None,
    ttl_seconds: int = 3600,
    can_publish: bool = True,
    can_subscribe: bool = True,
    can_publish_data: bool = True,
) -> str:
    """Generate a LiveKit-compatible JWT without storing secrets on clients."""
    now = int(time.time())
    payload = {
        "iss": api_key,
        "sub": identity,
        "iat": now,
        "nbf": now,
        "exp": now + ttl_seconds,
        "name": name or identity,
        "video": {
            "roomJoin": True,
            "room": room_name,
            "canPublish": can_publish,
            "canSubscribe": can_subscribe,
            "canPublishData": can_publish_data,
        },
    }
    return jwt.encode(payload, api_secret, algorithm="HS256")
