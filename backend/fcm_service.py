"""Firebase Cloud Messaging (FCM) sender for Antigravity -> Android outbound calls."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Protocol

import firebase_admin
from firebase_admin import credentials, messaging

from .models import ApprovalRequestRecord, CallSession


class FcmSender(Protocol):
    @property
    def is_configured(self) -> bool: ...

    async def send_incoming_call(self, fcm_token: str, session: CallSession) -> str: ...

    async def send_approval_request(
        self, fcm_token: str, approval: ApprovalRequestRecord
    ) -> str: ...


class FirebaseFcmService:
    """Sends high-priority data-only FCM pushes via firebase-admin."""

    def __init__(self, credentials_path: str | None):
        self._cred_path = Path(credentials_path) if credentials_path else None
        self._app: firebase_admin.App | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self._cred_path and self._cred_path.exists())

    def _ensure_app(self) -> firebase_admin.App:
        if not self.is_configured:
            raise RuntimeError(
                "Firebase Admin credentials not configured. Set FIREBASE_CREDENTIALS_PATH in .env."
            )
        if self._app is None:
            try:
                self._app = firebase_admin.get_app("rp_call_fcm")
            except ValueError:
                cred = credentials.Certificate(str(self._cred_path))
                self._app = firebase_admin.initialize_app(cred, name="rp_call_fcm")
        return self._app

    async def send_incoming_call(self, fcm_token: str, session: CallSession) -> str:
        app = self._ensure_app()
        data = {
            "type": "incoming_call",
            "call_id": session.call_id,
            "room_name": session.room_name,
            "bridge_id": session.bridge_id,
            "caller_name": session.caller_name,
            "reason": session.reason or "Antigravity is calling",
            "workspace": session.workspace or "",
            "created_at": session.created_at.isoformat(),
            "expires_at": (session.expires_at or session.created_at).isoformat(),
        }
        msg = messaging.Message(
            token=fcm_token,
            data=data,
            android=messaging.AndroidConfig(
                priority="high",
                ttl=45,
            ),
        )
        return await asyncio.to_thread(messaging.send, msg, app=app)

    async def send_approval_request(
        self, fcm_token: str, approval: ApprovalRequestRecord
    ) -> str:
        app = self._ensure_app()
        data = {
            "type": "approval_request",
            "approval_id": approval.approval_id,
            "call_id": approval.call_id,
            "bridge_id": approval.bridge_id,
            "source": approval.source,
            "tool_name": approval.tool_name,
            "title": approval.title,
            "risk_level": approval.risk_level.value,
            "workspace": approval.workspace or "",
            "command_or_path": (approval.command_or_path or "")[:240],
            "explanation": (approval.explanation or "")[:240],
            "requires_confirmation": "true" if approval.requires_confirmation else "false",
            "created_at": approval.created_at.isoformat(),
            "expires_at": approval.expires_at.isoformat(),
        }
        msg = messaging.Message(
            token=fcm_token,
            data=data,
            android=messaging.AndroidConfig(
                priority="high",
                ttl=90,
            ),
        )
        return await asyncio.to_thread(messaging.send, msg, app=app)
