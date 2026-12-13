# Setup & Installation Guide (Windows + Android)

## 1. Prerequisites

- **Windows 10/11** with **Python 3.12+**
- **Antigravity CLI (`agy`)** installed and authenticated (`agy --version`)
- **Flutter SDK** and **Android SDK / Gradle**
- **LiveKit Cloud** account (free `Build` tier) or self-hosted LiveKit server

---

## 2. Python Virtual Environment & Dependencies

```powershell
cd "D:\RP\RP test project\rp call"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

---

## 3. Antigravity CLI Verification

Verify `agy` is installed and authenticated:

```powershell
agy --version
agy acp --help
```

If not authenticated yet, run `agy` interactively or `agy acp --login` and complete Google sign-in.

---

## 4. Local Voice Models (Piper TTS & Faster-Whisper STT)

### Piper TTS (`en_US-lessac-medium`)
```powershell
New-Item -ItemType Directory -Force "D:\RP\RP test project\rp call\models\piper" | Out-Null
.\.venv\Scripts\python.exe -m piper.download_voices --download-dir "D:\RP\RP test project\rp call\models\piper" en_US-lessac-medium
```

### Faster-Whisper (`base`)
`faster-whisper` downloads the `Systran/faster-whisper-base` CTranslate2 model automatically on first use and caches it in `%USERPROFILE%\.cache\huggingface\hub`.

---

## 5. Environment Configuration (`.env`)

Copy `.env.example` to `.env` and fill in your real values (never commit `.env`):

```powershell
Copy-Item .env.example .env
```

Required variables:

| Variable | Description |
|---|---|
| `RP_BACKEND_HOST` | Bind host for FastAPI (e.g., `0.0.0.0` for LAN or `127.0.0.1` for local) |
| `RP_BACKEND_PORT` | Backend port (default `8000`) |
| `RP_CLIENT_BEARER_TOKEN` | Secret bearer token entered in Android Settings |
| `RP_BRIDGE_SECRET` | Shared secret between Backend and Windows PC Bridge |
| `LIVEKIT_URL` | LiveKit WebSocket URL (`wss://<project>.livekit.cloud`) |
| `LIVEKIT_API_KEY` | LiveKit API key (backend only) |
| `LIVEKIT_API_SECRET` | LiveKit API secret (backend only) |
| `RP_ALLOWED_WORKSPACES` | Semicolon- or comma-separated list of approved local directories |
| `RP_DEFAULT_WORKSPACE` | Default workspace path for new calls |
| `RP_ENABLE_VOICE_AGENT` | Set `true` to enable LiveKit `VoiceCallRunner` on the PC Bridge |
| `RP_ENABLE_STANDBY_ACP` | Keep an authenticated Antigravity ACP session available while no voice call is active (default `true`) |
| `RP_AGY_EXECUTABLE` | Antigravity CLI executable path/name (default `agy`) |

---

## 6. Running Backend & PC Bridge

Terminal 1 (FastAPI Backend):
```powershell
cd "D:\RP\RP test project\rp call"
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 0.0.0.0 --port 8000
```

Terminal 2 (Windows PC Bridge):
```powershell
cd "D:\RP\RP test project\rp call"
.\.venv\Scripts\python.exe -m pc_bridge.bridge
```

---

### Start at Windows sign-in

The bridge maintains an authenticated backend WebSocket, reconnects after interruptions, monitors ACP health, and recovers its standby ACP session. To install a per-user Task Scheduler task that starts the backend and bridge at sign-in, run PowerShell from the project directory:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_startup.ps1
```

To start both services manually in hidden windows, run `.\scripts\start_rp_call.ps1`. Remove the scheduled task with `Unregister-ScheduledTask -TaskName 'RP CALL Backend and PC Bridge' -Confirm:$false`. The launcher binds the backend to the PC network interfaces for Wi-Fi phones; keep Windows Firewall scoped to a trusted private network and do not forward port 8000 from your router or expose it publicly.

## 7. Building & Installing the Android App

```powershell
cd "D:\RP\RP test project\rp call\android_app"
flutter pub get
flutter build apk --target-platform android-arm64 --release
```

### USB Debugging Setup (Recommended for Local Testing)
1. Enable **Developer options** and **USB debugging** on your Android phone, then connect via USB.
2. Verify the device is detected and forward port `8000` over USB:
   ```powershell
   adb devices
   adb install -r build\app\outputs\flutter-apk\app-release.apk
   adb reverse tcp:8000 tcp:8000
   ```
3. In **RP CALL → Settings** on your phone:
   - Set **Backend URL** to `http://127.0.0.1:8000` (forwarded via `adb reverse`).
   - Paste `RP_CLIENT_BEARER_TOKEN` from your local `.env`.
   - Tap **Save & Register Device**.

### LAN Alternative (Over Wi-Fi Without USB)
1. **Generate strong tokens** for `.env` (minimum 32 characters; startup fails if placeholders or short tokens are used):
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
   Set `RP_CLIENT_BEARER_TOKEN`, `RP_BRIDGE_SECRET`, and `LIVEKIT_API_SECRET` in `.env`.
2. **Assign a static LAN IP** to your Windows PC (via router DHCP reservation or Windows network settings) so your Android app's Backend URL does not break after reboots.
3. **Bind to LAN:** Set `RP_BACKEND_HOST=0.0.0.0` in `.env` (or pass `--host 0.0.0.0` to `uvicorn`, as `scripts/start_rp_call.ps1` does). Only do this on a trusted private LAN or Tailscale.
4. **Windows Firewall (Private profile only):** Allow inbound TCP port `8000` only on your Private network profile:
   ```powershell
   New-NetFirewallRule -DisplayName "RP CALL Backend (LAN)" -Direction Inbound -LocalPort 8000 -Protocol TCP -Action Allow -Profile Private
   ```
5. **Android cleartext HTTP/WS requirement:** `android_app/android/app/src/main/AndroidManifest.xml` sets `android:usesCleartextTraffic="true"` so the app can reach `http://<YOUR_PC_LAN_IP>:8000` and `ws://<YOUR_PC_LAN_IP>:8000` over your local LAN. For stricter production builds, replace this with an Android `network_security_config.xml` limited specifically to your PC's static LAN IP (or terminate TLS in front of the backend).
6. Set **Backend URL** in Android **Settings** to `http://<YOUR_PC_LAN_IP>:8000`, paste `RP_CLIENT_BEARER_TOKEN`, and tap **Save & Register Device**.

---

## 8. Antigravity → Android Outbound Calling (Optional)

1. Download your Firebase Admin SDK service account JSON (`rp-claude-code`) and save it as `D:\RP\RP test project\rp call\firebase-service-account.json` (gitignored).
2. Set `FIREBASE_CREDENTIALS_PATH=D:\RP\RP test project\rp call\firebase-service-account.json` in `.env` and restart `uvicorn`.
3. Tap **Save & Register Device** in Android Settings to register the device's FCM token.
4. Trigger a call from the PC:
   ```powershell
   .\.venv\Scripts\python.exe -m pc_bridge.call_phone --reason "Ready to review"
   ```

---

## 9. Known Limitations

- **In-memory backend state:** Restarting `uvicorn` clears registered devices and active calls; tap **Save & Register Device** again after a backend restart (or use `/ws/client` auto-reconnect registration).
- The Android app uses the authenticated WebSocket for immediate approval events while connected and REST polling/history refresh to recover after network loss. Background push delivery requires Firebase Android configuration and Admin SDK credentials.
