# RP CALL — Antigravity Voice Call System

RP CALL is a real-time Android voice-calling system that connects your phone directly to the **Antigravity** coding agent (`agy acp --stdio`) running on your Windows PC over LiveKit.

**Antigravity is the sole coding and reasoning agent.** The voice layer handles only audio transport, local speech-to-text, turn detection, and local text-to-speech.

---

## System Overview

```text
Android Flutter App (android_app/)
   │  HTTPS + Bearer Auth ──► FastAPI Backend (backend/)
   │                               ▲
   │  WebRTC Audio + rp_call Data  │ Authenticated WS (/ws/bridge)
   ▼                               ▼
LiveKit Room ◄──────────────► Windows PC Bridge (pc_bridge/)
                                   │  VoiceCallRunner (voice_agent/)
                                   │   - Silero VAD
                                   │   - faster-whisper STT (local base)
                                   │   - AntigravityLLM -> PcBridgeService
                                   │   - Piper TTS (local en_US-lessac-medium)
                                   ▼
                              Antigravity ACP (`agy acp --stdio`)
```

---

RP CALL keeps Antigravity connected through a persistent authenticated PC Bridge and standby ACP session. The Android app can receive PC-initiated calls and approve or reject ACP permission requests while no voice call is active. See `SETUP.md` for Windows startup and Firebase setup.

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
