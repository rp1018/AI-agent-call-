# API & Data-Channel Reference

## 1. REST Endpoints (`backend/app.py`)

All `/api/*` endpoints require:
- `Authorization: Bearer <RP_CLIENT_BEARER_TOKEN>`
- Optional `X-User-Id` and `X-Device-Id`

| Method & Path | Description |
|---|---|
| `GET /health` | Public health check: `status`, `bridge_online`, `antigravity_ready`, `active_calls`. |
| `POST /api/devices/register` | Registers an Android device (`device_id`, `platform`, `device_name`, `app_version`). |
| `GET /api/bridge/status` | Lists registered PC bridges, online state, `antigravity_ready`, and `allowed_workspaces`. |
| `POST /api/calls/start` | Starts a call on an online bridge, launches `agy acp --stdio`, returns `JoinCallResponse` (`call_id`, `room_name`, `livekit_url`, `access_token`). |
| `GET /api/calls/{call_id}` | Returns `CallSession` (`status`, `acp_session_id`, `workspace`). |
| `GET /api/calls/{call_id}/join` | Mints a fresh short-lived LiveKit JWT for reconnecting to an active call. |
| `POST /api/calls/{call_id}/prompt` | Sends a text prompt (`{"text": "..."}`) to the active ACP session. |
| `POST /api/calls/{call_id}/cancel` | Sends `session/cancel` to abort the running ACP turn. |
| `POST /api/calls/{call_id}/end` | Ends the call and terminates the ACP subprocess. |
| `GET /api/calls/{call_id}/events` | Lists streamed `agent_update`, `prompt_result`, and `approval_request` events. |
| `GET /api/calls/{call_id}/approvals` | Lists `ApprovalRequestRecord` items for the call. |
| `POST /api/approvals/{approval_id}/decide` | Submits `{"decision": "approve" \| "reject", "option_id": "..."}`. Returns `409 Conflict` if already resolved. |

---

## 2. PC Bridge WebSocket (`/ws/bridge`)

Authenticated via header `x-bridge-secret: <RP_BRIDGE_SECRET>`.

- **Bridge → Backend:** `register`, `heartbeat`, `session_ready`, `session_error`, `agent_update`, `prompt_result`, `approval_request`.
- **Backend → Bridge:** `registered`, `heartbeat_ack`, `start_session`, `prompt`, `cancel`, `approval_decision`, `end_session`.

---

## 3. LiveKit Data Channel (`topic: "rp_call"`)

- **Voice Agent → Android:**
  - `{"type": "transcript", "speaker": "user"|"agent", "text": "...", "is_final": bool}`
  - `{"type": "agent_state", "state": "listening"|"thinking"|"speaking"|"idle"}`
  - `{"type": "task_progress", "tool_call_id": "...", "title": "...", "kind": "...", "status": "..."}`
  - `{"type": "approval_request", "approval_id": "...", "tool_name": "...", "title": "...", "kind": "...", "locations": [...], "raw_input": {...}, "options": [...]}`
  - `{"type": "approval_resolved", "approval_id": "...", "status": "approved"|"rejected"|"expired"|"cancelled"}`
- **Android → Voice Agent:**
  - `{"type": "cancel_task", "call_id": "..."}`
