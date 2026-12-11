"""Pydantic models for RP CALL backend APIs and bridge protocol."""

from datetime import datetime
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class CallStatus(str, Enum):
    RINGING = "ringing"
    ANSWERED = "answered"
    CONNECTING = "connecting"
    ACTIVE = "active"
    REJECTED = "rejected"
    EXPIRED = "expired"
    ENDED = "ended"
    FAILED = "failed"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class HealthResponse(BaseModel):
    status: str
    bridge_online: bool
    antigravity_ready: bool
    fcm_configured: bool = False
    active_calls: int


class DeviceRegisterRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    platform: str = Field(default="android", max_length=32)
    device_name: str = Field(default="Android Device", max_length=128)
    app_version: str = Field(default="1.0.0", max_length=32)
    fcm_token: str | None = Field(default=None, max_length=512)


class DeviceRecord(BaseModel):
    device_id: str
    user_id: str
    platform: str
    device_name: str
    app_version: str
    fcm_token: str | None = None
    registered_at: datetime


class StartCallRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    workspace: str | None = Field(default=None, max_length=512)
    bridge_id: str | None = Field(default=None, max_length=128)


class OutboundCallRequest(BaseModel):
    device_id: str | None = Field(default=None, max_length=128)
    bridge_id: str | None = Field(default=None, max_length=128)
    workspace: str | None = Field(default=None, max_length=512)
    caller_name: str = Field(default="Antigravity", max_length=64)
    reason: str = Field(default="Antigravity is calling you", max_length=256)


class DeclineCallRequest(BaseModel):
    device_id: str | None = None
    reason: str = "declined_by_user"


class CallSession(BaseModel):
    call_id: str
    user_id: str
    device_id: str
    bridge_id: str
    room_name: str
    workspace: str | None = None
    caller_name: str = "Antigravity"
    reason: str | None = None
    status: CallStatus
    acp_session_id: str | None = None
    created_at: datetime
    expires_at: datetime | None = None
    answered_at: datetime | None = None
    ended_at: datetime | None = None
    end_reason: str | None = None


class JoinCallResponse(BaseModel):
    call_id: str
    room_name: str
    livekit_url: str
    access_token: str
    participant_identity: str
    bridge_online: bool


class EndCallRequest(BaseModel):
    device_id: str | None = None
    reason: str = "ended_by_client"


class PromptRequest(BaseModel):
    text: str = Field(min_length=1, max_length=16000)


class ApprovalOption(BaseModel):
    option_id: str
    name: str
    kind: str


class ApprovalRequestRecord(BaseModel):
    approval_id: str
    call_id: str
    bridge_id: str
    tool_name: str
    title: str
    kind: str
    locations: list[str] = Field(default_factory=list)
    raw_input: dict[str, Any] = Field(default_factory=dict)
    options: list[ApprovalOption] = Field(default_factory=list)
    status: ApprovalStatus = ApprovalStatus.PENDING
    selected_option_id: str | None = None
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    option_id: str | None = None


class BridgeStatusRecord(BaseModel):
    bridge_id: str
    online: bool
    antigravity_ready: bool
    allowed_workspaces: list[str] = Field(default_factory=list)
    default_workspace: str | None = None
    last_heartbeat: datetime | None = None
    connected_at: datetime | None = None
