# Audixa — Deployment Guide (Free Vercel + Cloudflare Tunnel & Docker)

Audixa supports three independent ways to run without altering the UI or offline behavior:

1. **Offline Localhost (College Viva Default):** `.\run.bat` → `http://127.0.0.1:5000` (Flask, local `data/audixa.db`).
2. **Free Online Demo (Vercel Hobby + Cloudflare Quick Tunnel + Windows Waitress):** `.\run_online.bat` → `127.0.0.1:5001` (Waitress WSGI, isolated `demo_data/`).
3. **Cloud Container Deployment (Optional Paid Render Standard Docker):** `Dockerfile` + `render.yaml` (`gunicorn wsgi:app`).

---

## Option A (Free): Vercel Hobby + Cloudflare Quick Tunnel (Windows Demo Backend)

Run the frontend publicly for free on **Vercel Hobby** while streaming real Faster-Whisper `small` CPU `int8` inference securely from your Windows laptop via **Cloudflare Quick Tunnel**.

### Why It Works Without Paid Hosting
- **Zero hosting charges:** Vercel Hobby is free for static sites (`frontend/`), and Cloudflare Quick Tunnels (`cloudflared tunnel --url http://127.0.0.1:5001`) provide a temporary HTTPS URL with zero paid subscription.
- **Strict isolation from private local data:** `demo_server.py` stores everything in `demo_data/` (`audixa_demo.db`, `uploads/`, `processed/`, `cache/`, `.secret_key`) with `AUDIXA_ALLOW_LEGACY_LOCAL=0` so none of your offline `data/` recordings are ever visible online.
- **Cloudflare 100 MB cap compatibility:** Sets `AUDIXA_MAX_FILE_BYTES=83886080` (**80 MiB**) so multipart uploads remain safely under Cloudflare's 100 MB request-body ceiling, synced dynamically to the browser via `POST /api/session`.
- **HTTPS signed media streaming:** Configures Waitress `trusted_proxy="127.0.0.1"` + Flask `ProxyFix` so signed `?mt=` audio URLs use `https://<your-tunnel>.trycloudflare.com/api/audio/<id>?mt=...` with HTTP `206` byte-range support and zero third-party cookie dependency.

### Step 1 — Install `cloudflared` (Once on Windows)
```powershell
winget install Cloudflare.cloudflared
```
*(Reopen PowerShell afterwards and check `cloudflared --version`.)*

### Step 2 — Start Cloudflare Quick Tunnel
In PowerShell Terminal 1:
```powershell
cloudflared tunnel --url http://127.0.0.1:5001
```
Copy the temporary HTTPS URL printed by Cloudflare, e.g.:
`https://random-words-example.trycloudflare.com`

### Step 3 — Deploy Frontend on Vercel Hobby
1. Sign in to **Vercel** and import `https://github.com/dakshvrajput007mv-create/Audixa`.
2. Set:
   - **Framework Preset:** `Other`
   - **Root Directory:** `frontend`
   - **Build Command:** `node build.mjs`
   - **Output Directory:** `dist`
3. Add Environment Variable:
   - `API_BASE_URL` = `https://random-words-example.trycloudflare.com` *(your Cloudflare Quick Tunnel HTTPS URL, no trailing slash)*
4. Click **Deploy** (or redeploy whenever the Quick Tunnel URL changes) and copy your exact Vercel origin, e.g. `https://audixa.vercel.app`.

### Step 4 — Start Windows Waitress Demo Backend (`run_online.bat`)
In PowerShell Terminal 2 (inside `AudixaNew`):
```powershell
.\run_online.bat https://audixa.vercel.app
```
Verify local demo health and model readiness:
- Health check: `http://127.0.0.1:5001/health`
- Readiness check: `http://127.0.0.1:5001/ready`
- Public tunnel health check: `https://random-words-example.trycloudflare.com/health`

*(Quick Tunnel URLs are temporary per `cloudflared` run. Whenever you restart `cloudflared`, update `API_BASE_URL` in Vercel and redeploy the static frontend.)*

---

## Option B (Optional Paid Cloud Container): Render Docker + Vercel

Benchmarking Faster-Whisper `small` (CPU `int8`) showed **706.1 MB peak RSS** (1–5 min audio) to **993.1 MB** (10 min audio), exceeding Render Free/Starter `512 MB` limits:
- **Minimum Render Plan:** `Standard` (`1 CPU`, `2 GB RAM`, `$25/month`) + `5 GB` Persistent Disk mounted at `/data` (`$1.25/month`, total `~$26.25/month`).
- **Settings:** Runtime `Docker`, Branch `main`, `./Dockerfile`, Health Check Path `/health`, region `Singapore`, plus env vars from `.env.example` / `render.yaml`.

---

## Production Security, Quotas & Retention Policy

- **Session isolation:** Signed `X-Audixa-Session` header tokens stored first-party in `localStorage` scope all recordings, playback, edits, chapters, exports, retries, and deletes (`401`/`403` otherwise).
- **Scoped media URLs:** Short-lived signed `?mt=` tokens (`900 s` TTL, bound to `session_id` + `transcript_id`) authorize `<audio>` / WaveSurfer HTTP `206` byte-range requests safely across origins.
- **Rate limits & automatic cleanup:** Defaults to `15` uploads/hour per session, `60`/hour globally, `240` API calls/min, `2 GiB` demo storage cap (`3.5 GB` Render), and automatic cleanup of finished visitor recordings older than `AUDIXA_RETENTION_HOURS=24` (active jobs and offline local DB rows in `data/` are never deleted).

---

## Maintaining Frontend Sync

Whenever `templates/` or `static/` changes, regenerate `frontend/` before committing:
```powershell
.\.venv\Scripts\python.exe scripts\build_frontend.py
```
