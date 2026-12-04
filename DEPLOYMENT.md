# Audixa — Production Deployment Guide (Render + Vercel + Localhost)

Audixa uses a clean split deployment in production while preserving a 100% offline localhost workflow for college viva demonstrations:

- **Backend (Render Docker Web Service):** Python 3.12 + Gunicorn (1 worker, 8 threads) + Faster-Whisper `small` (CPU `int8`) + FFmpeg + SQLite3 + `/data` Persistent Disk.
- **Frontend (Vercel Static Hosting):** Static HTML/CSS/JS synced from `templates/` and `static/` into `frontend/`, built via `node build.mjs` with `API_BASE_URL`.
- **Offline Localhost:** `.\run.bat` or `.\.venv\Scripts\python.exe app.py` at `http://127.0.0.1:5000`.

---

## 1. Minimum Render Hosting Requirements & Estimated Cost

Benchmarking Faster-Whisper `small` (CPU `int8`) on Audixa showed **706.1 MB peak RSS** for 1–5 minute audio and **993.1 MB peak RSS** for 10-minute audio:

- **Why Render Free (`512 MB`, no disk) and Starter (`0.5 CPU`, `512 MB`, `$7/mo`) are insufficient:** Both cap memory at `512 MB`, which will OOM-kill Faster-Whisper `small`, and Free instances spin down with no persistent disk.
- **Minimum Supported Tier:** **Render `Standard` (`1 CPU`, `2 GB RAM`, `$25/month`)** + **Persistent Disk (`5 GB`, `$0.25/GB/mo` = `$1.25/month`)**.
- **Estimated Total:** **~$26.25 / month** (prorated by the second while running).

---

## 2. Step-by-Step Render Backend Deployment

1. Sign in to the **Render Dashboard** and choose **New + -> Web Service** (or **Blueprint** using `render.yaml`, after reviewing the `$25/mo + $1.25/mo` cost).
2. Connect GitHub repository: `https://github.com/dakshvrajput007mv-create/Audixa` (`main` branch).
3. Configure service settings:
   - **Name:** `audixa-backend`
   - **Runtime:** `Docker`
   - **Region:** `Singapore` (or nearest available region)
   - **Branch:** `main`
   - **Dockerfile Path:** `./Dockerfile`
   - **Instance Type:** `Standard` (`1 CPU`, `2 GB RAM`)
   - **Health Check Path:** `/health`
4. Attach a **Persistent Disk**:
   - **Name:** `audixa-data`
   - **Mount Path:** `/data`
   - **Size:** `5 GB` (stored folders: `/data/audixa.db`, `/data/uploads/`, `/data/processed/`, `/data/models/`, `/data/cache/`)
5. Set **Environment Variables** on Render:
   - `AUDIXA_ENV` = `production`
   - `AUDIXA_SECRET_KEY` = *(click Generate for a random 64-char secret)*
   - `AUDIXA_DATA_DIR` = `/data`
   - `DATABASE_PATH` = `/data/audixa.db`
   - `AUDIXA_MEDIA_DIR` = `/data/processed`
   - `AUDIXA_CACHE_DIR` = `/data/cache`
   - `MODEL_CACHE_DIR` = `/data/models`
   - `AUDIXA_AUTO_DOWNLOAD_MODEL` = `1`
   - `AUDIXA_ALLOW_LEGACY_LOCAL` = `0`
   - `AUDIXA_RETENTION_HOURS` = `24`
   - `AUDIXA_MAX_STORAGE_BYTES` = `3500000000`
   - `AUDIXA_ALLOWED_ORIGINS` = `http://127.0.0.1:5000` *(update with your `https://<your-vercel-app>.vercel.app` URL right after Vercel deploys!)*
6. Deploy and verify `https://<your-render-service>.onrender.com/health` returns `{"status": "ok"}` and `/ready` returns `{"status": "ready", "model_loaded": true}`.

---

## 3. Step-by-Step Vercel Frontend Deployment

1. Sign in to **Vercel** and click **Add New... -> Project**.
2. Import `https://github.com/dakshvrajput007mv-create/Audixa`.
3. Configure project settings:
   - **Project Name:** `audixa`
   - **Framework Preset:** `Other`
   - **Root Directory:** `frontend`
   - **Build Command:** `node build.mjs`
   - **Output Directory:** `dist`
4. Add **Environment Variable** in Vercel:
   - `API_BASE_URL` = `https://<your-render-service>.onrender.com` *(exact Render HTTPS URL, no trailing slash)*
5. Click **Deploy**. Vercel will inject `API_BASE_URL` into `dist/assets/js/config.js` and configure `/editor/:id` -> `/editor.html` via `frontend/vercel.json`.

---

## 4. Connect Vercel Origin to Render CORS (Required Final Step)

After Vercel gives you your live origin (e.g. `https://audixa.vercel.app`):
1. Open your Render `audixa-backend` service -> **Environment**.
2. Update `AUDIXA_ALLOWED_ORIGINS` to:
   `https://<your-vercel-app>.vercel.app`
3. Save changes and let Render restart with the new allowed origin.

---

## 5. Production Security, Quotas & Retention Policy

- **Session isolation:** Each browser visitor automatically receives a signed `X-Audixa-Session` token (stored first-party in `localStorage` so cross-origin browsers with third-party cookies blocked still work). Every endpoint (`status`, `transcript`, `chapters`, `export`, `retry`, `delete`, `history`, `audio`) validates ownership (`401`/`403` on unauthorized access).
- **Scoped media URLs:** `GET /api/transcript/<id>` mints a short-lived signed `?mt=` token (`15-minute` TTL, bound to that specific recording & owner) for WaveSurfer/HTML5 `<audio>` HTTP `206` byte-range streaming without exposing permanent credentials in URLs.
- **Rate limits & storage cleanup:** Default production limits are `15` uploads/hour per session, `60`/hour globally, `240` API calls/min, `100 MiB` / `60 min` per file, and `3.5 GB` media cap. Finished visitor recordings older than `AUDIXA_RETENTION_HOURS=24` are pruned automatically (active jobs and offline local dev rows are never deleted).

---

## 6. Syncing Frontend Edits (Maintainers)

Whenever `templates/` or `static/` changes, regenerate the static `frontend/` bundle before committing:
```powershell
.\.venv\Scripts\python.exe scripts\build_frontend.py
```
