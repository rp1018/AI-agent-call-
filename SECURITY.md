# Security & Permission Model

## 1. Core Security Guarantees

1. **No Inbound Public PC Exposure:** The Windows PC Bridge initiates an outbound authenticated WebSocket connection (`x-bridge-secret`) to the Backend and outbound WebRTC/WSS to LiveKit. No local ports on the PC need to be exposed to the public internet.
2. **Server-Side Secrets Only:** `LIVEKIT_API_SECRET` and `RP_BRIDGE_SECRET` live only in `.env` on the Backend/Bridge. The Android APK only receives short-lived, room-scoped LiveKit participant JWTs and stores its own client bearer token in `flutter_secure_storage`.
3. **No Unrestricted Execution:** `agy acp --stdio` is **never** launched with `--dangerously-skip-permissions`.
4. **Workspace Boundary Enforcement (`pc_bridge/workspace_guard.py`):**
   - Validates `cwd` at `session/new` against `RP_ALLOWED_WORKSPACES`.
   - Inspects `locations` and `rawInput` path arguments (`Path`, `TargetFile`, `DirectoryPath`, `SearchPath`, `cwd`) on every `session/request_permission` request.
   - Blocks `CommandLine` strings containing `..` traversal or `C:\Windows` / `C:\Users` references outside approved workspaces.
   - Out-of-workspace requests are rejected immediately without prompting the user and logged as `workspace_violation`.
5. **Explicit Approval & Deduplication:**
   - Every protected operation (`write_file`, `edit_file`, `run_command`) pauses at `session/request_permission` until the user explicitly taps **Approve** or **Reject** on Android.
   - Runtime ACP `optionId` values (`allow_once`, `reject_once`) are inspected dynamically rather than hardcoded.
   - Duplicate decisions return `409 Conflict`; expired or cancelled requests automatically reject.
6. **Secret Redaction & Audit Logging (`pc_bridge/redaction.py`, `pc_bridge/audit.py`):**
   - Redacts `Bearer` tokens, `sk-*`, `AIza*`, and sensitive env/key assignments from audit logs (`audit_logs/audit.jsonl`), `approval_request` payloads, and TTS speech output (`voice_agent/text_sanitizer.py`).
   - Mobile approval decisions require the authenticated client token, registered device identity, matching pending approval ID, valid ACP option ID, and an unexpired request. High-risk approvals require a second confirmation in the app.
   - Keep port 8000 on a trusted private network only. Do not configure router port forwarding or expose the backend directly to the public internet.
