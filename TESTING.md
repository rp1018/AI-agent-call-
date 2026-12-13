# Testing & Verification Guide

## 1. Python Backend, PC Bridge & Voice Pipeline Tests

```powershell
cd "D:\RP\RP test project\rp call"
.\.venv\Scripts\python.exe -m pytest tests -v
```

### Test Suites
- `tests/test_backend.py`: Unauthorized REST/WS rejection (`401`/`4401`), device registration, PC offline (`503`), LiveKit HS256 JWT claims, runtime `optionId` picker, and duplicate approval (`409`).
- Android approval UI syncs over authenticated `/ws/client` while connected and recovers history using `GET /api/approvals` after reconnect.
- `tests/test_workspace_guard.py`: Approved workspace validation, `..` traversal rejection, and out-of-workspace tool arg blocking.
- `tests/test_bridge_acp_e2e.py`: Full Backend ↔ WS PC Bridge ↔ real `agy acp --stdio` lifecycle (read, approved write, rejected write, multi-turn recall, `session/cancel`, WS reconnect recovery, `audit.jsonl`).
- `tests/test_voice_pipeline.py`: Text sanitization, Piper TTS → `faster-whisper` (`base`) round-trip, Silero VAD, error handling, and E2E audio → STT → `AntigravityLLM` → real `agy acp` → Piper TTS + interruption.
- `tests/test_phase5_tools.py`: Secret redaction, command traversal blocking, out-of-workspace ACP rejection, approval timeout, cancel-during-pending-approval, and real ACP `run_command` terminal approval.
- `tests/test_phase6_matrix.py`: Antigravity unavailable (`503`), tool failure handling, repeated calls/cleanup, and local latency/RSS measurements.

---

## 2. Flutter Android Tests & Static Analysis

```powershell
cd "D:\RP\RP test project\rp call\android_app"
flutter analyze
flutter test
```

- `test/api_service_test.dart`: `ApiService` contract tests (`http.MockClient`).
- `test/call_controller_test.dart`: `LiveKitService.handleRawDataBytes`, `AppController` call lifecycle, transcripts, approvals, `approval_resolved`, reconnect, and cleanup (`FakeVoiceService`, `InMemorySecureStore`).
- `test/widget_test.dart`: `HomeScreen`, `ActiveCallScreen`, and `ApprovalCard` widget tests.

---

## 3. Physical Device Verification Checklist (Pending)

To verify the live end-to-end phone call once `.env` is configured and an Android device is connected:
1. Start Backend (`uvicorn backend.app:app --host 0.0.0.0 --port 8000`) and PC Bridge (`python -m pc_bridge.bridge`).
2. Install APK (`adb install -r android_app\build\app\outputs\flutter-apk\app-debug.apk`).
3. Configure Backend URL and Bearer token in RP CALL **Settings** → **Save & Register Device**.
4. Tap **Call Antigravity**, grant mic permission, speak a request in the disposable workspace, verify live transcript + Piper TTS audio + explicit Approve/Reject card, and verify clean hangup.
