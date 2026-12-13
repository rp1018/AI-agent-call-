# Architecture — RP CALL

## 1. End-to-End Request & Audio Flow

```text
[Android Flutter App]
   │
   ├── 1. POST /api/calls/start (Bearer Auth)
   │      └──► [FastAPI Backend]
   │             ├── Mints short-lived client LiveKit JWT
   │             ├── Mints short-lived agent LiveKit JWT
   │             └── Sends `start_session` over WS /ws/bridge
   │
   ├── 2. Joins LiveKit Room with client JWT
   │      └── Publishes mic audio, subscribes to agent audio + `rp_call` data channel
   │
   └── 3. Speaks naturally
          │
          ▼
[LiveKit Room] ◄──► [VoiceCallRunner (voice_agent/session_runner.py)]
                       ├── Silero VAD detects speech boundaries & barge-in
                       ├── FasterWhisperSTT (`base`, CPU int8) transcribes locally
                       ├── AntigravityLLM forwards prompt to PcBridgeService
                       │      └──► [AcpProcessClient] ──► `agy acp --stdio`
                       │             ├── Streams `agent_message_chunk` -> TextSanitizer -> PiperTTS
                       │             ├── Routes `tool_call` / `tool_call_update` -> `task_progress`
                       │             └── Routes `session/request_permission` -> Backend + Data Channel
                       └── PiperTTS (`en_US-lessac-medium.onnx`) synthesizes 22.05 kHz PCM
```

---

## 2. Component Responsibilities

### A. Android Flutter App (`android_app/`)
- **State Management:** Riverpod (`AppController` in `lib/features/call_state/call_controller.dart`).
- **Secure Storage:** `flutter_secure_storage` stores `backendUrl`, `apiAuthToken`, `userId`, `deviceId`, and `deviceName`. LiveKit API secrets are **never** embedded in the APK.
- **UI Screens:**
  - `HomeScreen`: System readiness, call controls, pending approvals, and approval history, including off-call approvals.
  - `ActiveCallScreen`: Call timer, LiveKit connection status, `Listening`/`Thinking`/`Speaking` badge, streaming transcript, horizontal `task_progress` strip, Mute, Speaker, Cancel Task, and End Call.
  - `ApprovalCard`: Explicit **Approve** / **Reject** UI displaying `toolName`, `title`, affected `locations`, and `CommandLine` (when present).
  - `SettingsScreen`: Backend URL, obscured Bearer token, device registration, mic permission controls, and troubleshooting status.

### B. FastAPI Backend (`backend/`)
- Validates Android clients via constant-time Bearer token verification (`backend/auth.py`).
- Validates the Windows PC Bridge via `x-bridge-secret` on `/ws/bridge`.
- Mints room-scoped, short-lived HS256 LiveKit JWTs (`backend/livekit_tokens.py`).
- Manages call state, approval records, and duplicate-approval protection (`409 Conflict`).
- Maintains authenticated Android WebSocket snapshots/events and sweeps expired calls and approvals, rejecting timed-out ACP requests.

### C. Windows PC Bridge (`pc_bridge/`)
- Connects outbound to the Backend over `/ws/bridge` (no inbound public ports required on the PC).
- Keeps a standby ACP session, reports verified ACP readiness, and recovers after ACP or network termination.
- Spawns and manages `agy acp --stdio` per call (`pc_bridge/acp_client.py`) with a 16 MB stdout line buffer to accommodate large `available_commands_update` payloads.
- Enforces workspace boundaries (`pc_bridge/workspace_guard.py`), redacts secrets (`pc_bridge/redaction.py`), and writes append-only JSONL audit logs (`pc_bridge/audit.py`).

### D. Voice Pipeline (`voice_agent/`)
- Built on `livekit-agents==1.9.1`.
- `AntigravityLLM` (`voice_agent/antigravity_llm.py`) overrides `APIConnectOptions` (`max_retry=0`, `timeout>=120.0s`) so LiveKit does not prematurely abort or retry multi-step Antigravity tool turns.
- Interruptions (`asyncio.CancelledError` on `LLMStream`) invoke `cancel_turn` → `session/cancel` without destroying multi-turn ACP session context.
