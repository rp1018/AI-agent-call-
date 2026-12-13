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

## Security hardening
- Removed insecure default secrets in `backend/config.py`; added Pydantic `model_validator` enforcing >=32-character non-placeholder secrets (`rp_client_bearer_token`, `rp_bridge_secret`, `livekit_api_secret`) and relative `./audit_logs` default.
- Scrubbed `.env.example` tokens/paths to placeholders and relative paths, and added token-generation and `RP_BACKEND_HOST` guidance.
- Added `RP_ALLOW_REMOTE_PROMPT` (default `false`, returning `403` on `/api/acp/prompt`), removed `?token=` query-string WebSocket auth fallback, added `/ws/bridge` malformed-message `try/except` handling with safe `approval_id` validation, hardened `/api/calls/{call_id}/join` status and `device_id` checks, and added in-memory auth-failure rate limiting (`429`).
- Expanded `.gitignore` for `.env.*`, service-account JSONs, `key.properties`, `google-services.json`, logs, and `audit_logs/`.
- Documented trusted-LAN/Tailscale usage, Windows Firewall Private profile rule, secret rotation, and Android cleartext LAN configuration in `SECURITY.md` and `SETUP.md`.

- Added a persistent Antigravity ACP standby session with health recovery, bridge status reporting, and a singleton bridge lock.
- Added authenticated PC-initiated call signaling and off-call approval synchronization, expiration handling, and risk details.
- Added Android off-call approval inbox/history, authenticated WebSocket reconnect, approval polling recovery, and explicit confirmation for high-risk actions.
- Added per-user Windows sign-in startup scripts and removed obsolete claude-mem speech handling and setup note.

