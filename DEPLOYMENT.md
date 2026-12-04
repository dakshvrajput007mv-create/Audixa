# Audixa — Deployment, Automation & Troubleshooting Guide

Audixa supports three independent modes without modifying the UI or offline behavior:

1. **Offline Localhost (College Viva Default):** `.\run.bat` → `http://127.0.0.1:5000` (Flask, local `data/audixa.db`).
2. **Free Automated Online Demo (`https://audixa-jet.vercel.app`):** Vercel Hobby static frontend + Cloudflare Quick Tunnel + Windows Waitress WSGI (`127.0.0.1:5001`, isolated `demo_data/`), managed automatically by `scripts/audixa_online_manager.py`.
3. **Optional Paid Cloud Container (Render Docker):** `Dockerfile` + `render.yaml` (`gunicorn wsgi:app`).

---

## 1. Automated Everyday Workflow (Vercel + Cloudflare Tunnel + Waitress)

Once the Windows login task is registered, your daily workflow requires zero terminal commands:
1. Power on your laptop and sign into Windows.
2. `AudixaOnlineAutoStart` silently starts `scripts/audixa_online_manager.py` via `.venv\Scripts\pythonw.exe` in the background (no terminal window, detached from IDE/terminals).
3. The manager:
   - Starts or adopts the healthy `demo_server.py` backend on `127.0.0.1:5001` (prewarming `models/small`, `AUDIXA_ALLOW_LEGACY_LOCAL=0`, `AUDIXA_MAX_FILE_BYTES=83886080` = 80 MiB, `AUDIXA_RETENTION_HOURS=24`).
   - Starts or reuses a healthy Cloudflare Quick Tunnel targeting `http://127.0.0.1:5001`.
   - Checks `https://audixa-jet.vercel.app/assets/js/config.js` and updates Vercel `API_BASE_URL` + redeploys **only when the tunnel hostname changed** (with a `180 s` cooldown to protect free Vercel Hobby limits).
   - Monitors backend health every `30 s` and tunnel health every `60 s` using bounded exponential backoff (`2–32 s` backend, `5–60 s` tunnel, max 5 rapid restarts per 15 minutes).
4. Open **https://audixa-jet.vercel.app** from any device.

---

## 2. Windows Startup Task Scheduler Commands

No administrator privileges are needed (uses current-user `AtLogOn` trigger):

- **Install / Register Auto-Start Task:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\install_startup_task.ps1
  ```
- **Remove Auto-Start Task:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_startup_task.ps1
  ```

---

## 3. Backup Manual Controls

- **[START_AUDIXA_ONLINE.bat](./START_AUDIXA_ONLINE.bat):** Manually starts the single-instance background manager if stopped and waits for readiness.
- **[STOP_AUDIXA_ONLINE.bat](./STOP_AUDIXA_ONLINE.bat):** Cleanly stops ONLY the online manager, `demo_server.py` (port `5001`), and `cloudflared` (port `5001`). Leaves offline `http://127.0.0.1:5000` untouched.
- **[CHECK_AUDIXA_STATUS.bat](./CHECK_AUDIXA_STATUS.bat):** Displays manager status, local `5001` health/ready + Whisper state, Cloudflare tunnel URL/health/CORS preflight, live Vercel `API_BASE_URL` sync status, and offline port `5000` status.

---

## 4. Vercel Project Configuration (Must Stay Preserved)

The `audixa` project (`https://audixa-jet.vercel.app`) deploys automatically from GitHub `main` using:
- **Framework Preset:** `Other`
- **Root Directory:** `frontend`
- **Build Command:** `node build.mjs`
- **Output Directory:** `dist`
- **Production Branch:** `main`
- **Environment Variable:** `API_BASE_URL` (updated automatically by `audixa_online_manager.py` when tunnel hostname changes; never hardcoded in Git)

*Warning:* Always keep **Root Directory = `frontend`** in Vercel settings and never push from inside `frontend/` with CLI when `Root Directory = frontend` (to avoid `frontend/frontend` duplication or root `404 NOT_FOUND`). Root `.vercelignore` excludes `.venv/`, `models/`, `data/`, `demo_data/`, and secrets as extra protection.

---

## 5. Unavoidable Limitations & Windows Power Guidance

- **Laptop Sleep / Shutdown / Offline:** Because transcription runs locally on your laptop's CPU (`demo_server.py`), closing the lid/sleeping, shutting down Windows, or disconnecting Wi-Fi makes `https://audixa-jet.vercel.app` temporarily unable to transcribe until the laptop wakes/reconnects and the manager recovers the tunnel.
  - *Recommended manual Windows setting for presentations (never altered automatically):* In **Windows Settings -> System -> Power & battery**, set **Screen and sleep** to *Never* while plugged in during a live demo/viva.
- **Temporary Quick Tunnel URLs:** Cloudflare `trycloudflare.com` quick tunnels have no uptime SLA and assign a new random hostname after sleep or tunnel restarts; the manager detects this and updates Vercel (`~15–20 s` propagation).
- **Expired Vercel CLI Session:** If `vercel login` expires after prolonged inactivity, `audixa_online_manager.py` logs `"Vercel CLI login expired"` in `demo_data/logs/online_manager.log` and `CHECK_AUDIXA_STATUS.bat` — run `vercel login` once interactively to re-authenticate.

---

## 6. Troubleshooting

- **Logs location (excluded from Git):**
  - Manager & recovery log: `demo_data/logs/online_manager.log`
  - Waitress backend log: `demo_data/logs/demo_backend.log`
  - Cloudflare tunnel log: `demo_data/logs/cloudflared.log`
  - Runtime PID & status file: `demo_data/runtime_state.json`
- **Tunnel URL reachable slowly right after start:** Brand-new `*.trycloudflare.com` subdomains can take `15–60 s` to propagate on ISP DNS resolvers; re-run `CHECK_AUDIXA_STATUS.bat` after ~30 seconds.
- **Optional Paid Cloud Alternative (`Dockerfile` / `render.yaml`):** Render `Standard` (`1 CPU`, `2 GB RAM`, `$25/mo`) + `5 GB` Persistent Disk (`/data`, `$1.25/mo`). Free/Starter `512 MB` tiers will OOM-kill Faster-Whisper `small` (~706–993 MB Peak RSS).
