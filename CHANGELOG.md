# Changelog

## [0.7.0] — Phase 7: Documentation & Release Packaging
- Added `README.md`, `ARCHITECTURE.md`, `SETUP.md`, `API_REFERENCE.md`, `SECURITY.md`, `TESTING.md`, and `CHANGELOG.md`.
- Updated `.env.example` with voice-pipeline settings (placeholders only).
- Built release APKs (universal and split-per-ABI) and documented size breakdown.

## [0.6.0] — Phase 6: Integration Matrix & Debug APK
- Built Android debug APK (`app-debug.apk`) with `compileSdk = 37`.
- Added `tests/test_phase6_matrix.py` covering Antigravity-unavailable (`503`), tool failure, repeated calls, cleanup, and local latency/memory measurements.

## [0.5.0] — Phase 5: Tool Integration & Permission Hardening
- Discovered live Antigravity ACP tools (`read_file`, `write_file`, `edit_file`, `run_command`, `call_mcp_tool`, etc.).
- Added `pc_bridge/redaction.py` for secret redaction across audit logs, approvals, and TTS speech.
- Added `approval_resolved` data-channel sync and `CommandLine` display in Android `ApprovalCard`.
- Verified real `agy acp --stdio` `run_command` permission flow, timeout, and cancel-during-approval.

## [0.4.0] — Phase 4: Flutter Android Application
- Built `android_app/` (`com.rpcall.rp_call`) with `HomeScreen`, `ActiveCallScreen`, `ApprovalCard`, `SettingsScreen`, `ApiService`, `LiveKitService`, and Riverpod `AppController`.

## [0.3.0] — Phase 3: LiveKit Voice Pipeline
- Implemented `voice_agent/` (`FasterWhisperSTT`, `PiperTTS`, `AntigravityLLM`, `VoiceCallRunner` with Silero VAD and `rp_call` data channel).

## [0.2.0] — Phase 2: FastAPI Backend & Windows PC Bridge
- Implemented `backend/` (auth, LiveKit HS256 JWTs, call/approval APIs, `/ws/bridge`) and `pc_bridge/` (`AcpProcessClient`, `WorkspaceGuard`, `AuditLogger`, `PcBridgeService`).

## [0.1.0] — Phase 1: Antigravity Integration POC
- Verified `agy acp --stdio` and persistent `stream-json` in `poc/`.
# Unreleased

- Added a persistent Antigravity ACP standby session with health recovery, bridge status reporting, and a singleton bridge lock.
- Added authenticated PC-initiated call signaling and off-call approval synchronization, expiration handling, and risk details.
- Added Android off-call approval inbox/history, authenticated WebSocket reconnect, approval polling recovery, and explicit confirmation for high-risk actions.
- Added per-user Windows sign-in startup scripts and removed obsolete claude-mem speech handling and setup note.

