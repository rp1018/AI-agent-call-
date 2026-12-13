# RP CALL — Antigravity Voice Call System

RP CALL is a real-time Android voice-calling system that connects your phone directly to the **Antigravity** coding agent (`agy acp --stdio`) running on your Windows PC over LiveKit. Antigravity remains the sole coding and reasoning agent, while the voice pipeline handles audio transport, local speech-to-text, turn detection, and local text-to-speech, and the Windows PC Bridge enforces workspace boundaries and forwards tool permission requests to your phone for explicit approval.

---

## Features

- **Two-Way AI Calling:** Initiate calls from the Android app (*Call Antigravity*) or trigger outbound calls from your PC to your registered Android device via Firebase Cloud Messaging (FCM) with an Accept/Decline incoming-call screen.
- **Real-Time LiveKit Voice Pipeline:** Streams microphone audio and agent speech over LiveKit with Silero VAD turn detection, barge-in interruption handling (`session/cancel`), local `faster-whisper` STT, and local `Piper` TTS, alongside live transcripts and task progress updates.
- **Persistent PC Bridge & Mobile Approval Flow:** Keeps a standby Antigravity ACP session connected with automatic recovery, enforces workspace boundaries (`pc_bridge/workspace_guard.py`), redacts secrets from logs/speech, and delivers tool permission requests (`run_command`, `write_file`, `edit_file`) to your phone both during calls and off-call via `/ws/client` and FCM.

---

## Architecture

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

See [ARCHITECTURE.md](ARCHITECTURE.md) for component details.

---

## Quick Start

1. Copy `.env.example` to `.env` and generate strong 32+ character secrets (`python -c "import secrets; print(secrets.token_urlsafe(32))"`).
2. Configure LiveKit credentials (`LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`) and download the local Piper voice model.
3. Start the FastAPI backend (`uvicorn backend.app:app --host 127.0.0.1 --port 8000`, or `--host 0.0.0.0` on a trusted LAN) and the PC Bridge (`python -m pc_bridge.bridge`).
4. Build and install `android_app/`, then configure your Backend URL and `RP_CLIENT_BEARER_TOKEN` in **Settings**.

Full step-by-step instructions (including Windows startup scripts, ADB reverse, LAN setup, and optional FCM outbound calling) are in [SETUP.md](SETUP.md).

---

## Security Summary

- **Trusted LAN or Tailscale Only:** Plain HTTP/WS sends the client bearer token unencrypted; never expose port `8000` on public Wi-Fi or the public internet without TLS.
- **Server-Side Secrets & Header Auth:** `LIVEKIT_API_SECRET` and `RP_BRIDGE_SECRET` stay in `.env`; WebSocket endpoints require header authentication (`Authorization` / `x-bridge-secret`) and rate-limit repeated auth failures (`429`).
- **Explicit Approval & Workspace Guard:** Antigravity never runs with `--dangerously-skip-permissions`. Out-of-workspace paths are blocked automatically, and protected actions pause until explicitly approved or rejected on Android.

Read the full threat model and secret rotation steps in [SECURITY.md](SECURITY.md).

---

## Tech Stack

- **Android Client:** Flutter, Dart, Riverpod, `flutter_secure_storage`, `livekit_client`
- **Backend:** FastAPI, Pydantic Settings, Uvicorn, PyJWT
- **Voice Pipeline:** LiveKit Agents SDK, Silero VAD, `faster-whisper` (STT), Piper ONNX (TTS)
- **Push Notifications:** Firebase Cloud Messaging (FCM) + Firebase Admin SDK
- **Coding Agent & Bridge:** Antigravity ACP (`agy acp --stdio`), asynchronous JSON-RPC PC Bridge

---

## Demo

(screenshots/GIF coming)

---

## Repository Structure

```text
rp call/
├── backend/            # FastAPI auth, LiveKit JWT minting, session & approval state
├── pc_bridge/          # Windows PC daemon, ACP JSON-RPC client, workspace guard, audit log
├── voice_agent/        # LiveKit AgentSession, Silero VAD, faster-whisper STT, Piper TTS, AntigravityLLM
├── android_app/        # Flutter Android client (RP CALL)
├── tests/              # Automated Python unit & real-ACP integration tests
├── poc/                # Phase 1 ACP & stream-json POCs + disposable workspace
├── models/             # Local Piper ONNX voice models (gitignored)
├── .env.example        # Environment variable template (placeholders only)
├── ARCHITECTURE.md     # Detailed system & voice-pipeline architecture
├── SETUP.md            # Windows, LiveKit, and Android setup guide
├── API_REFERENCE.md    # REST, WebSocket, and LiveKit data-channel contracts
├── SECURITY.md         # Threat boundaries, approval gates, and redaction policy
├── TESTING.md          # Test suites, coverage, and real-device checklist
└── CHANGELOG.md        # Phase-by-phase delivery log
```

---

## Quick Links

- [Architecture Guide](ARCHITECTURE.md)
- [Setup & Installation (Windows + Android)](SETUP.md)
- [API & Data-Channel Reference](API_REFERENCE.md)
- [Security & Permission Model](SECURITY.md)
- [Testing & Verification](TESTING.md)
