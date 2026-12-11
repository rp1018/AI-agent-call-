"""CLI helper for Antigravity / PC Bridge to initiate an outbound call to Android."""

from __future__ import annotations

import argparse
import json
from urllib.parse import urlparse

import httpx

from .config import get_bridge_settings


def trigger_outbound_call(
    *,
    reason: str = "Antigravity wants to talk",
    device_id: str | None = None,
    workspace: str | None = None,
) -> dict:
    cfg = get_bridge_settings()
    parsed = urlparse(cfg.rp_bridge_backend_ws_url)
    scheme = "https" if parsed.scheme == "wss" else "http"
    base_url = f"{scheme}://{parsed.netloc}"

    payload = {
        "reason": reason,
        "caller_name": "Antigravity",
        **({"device_id": device_id} if device_id else {}),
        **({"workspace": workspace} if workspace else {}),
    }
    res = httpx.post(
        f"{base_url}/api/calls/outbound",
        headers={"x-bridge-secret": cfg.rp_bridge_secret},
        json=payload,
        timeout=15.0,
    )
    res.raise_for_status()
    return res.json()


def main():
    parser = argparse.ArgumentParser(description="Trigger Antigravity -> Android outbound call")
    parser.add_argument("--reason", default="Antigravity is calling you", help="Call reason")
    parser.add_argument("--device-id", default=None, help="Target Android device_id")
    parser.add_argument("--workspace", default=None, help="Approved workspace path")
    args = parser.parse_args()

    result = trigger_outbound_call(
        reason=args.reason,
        device_id=args.device_id,
        workspace=args.workspace,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
