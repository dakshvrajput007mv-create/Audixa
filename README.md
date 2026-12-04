# 🎙️ Audixa — AI Audio/Podcast Transcript & Chapter Marker Tool

[![Python](https://img.shields.io/badge/Python-3.12-blue.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.1-black.svg?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Speech AI](https://img.shields.io/badge/Engine-faster--whisper%20(CTranslate2)-darkolivegreen.svg)](https://github.com/SYSTRAN/faster-whisper)
[![Waveform](https://img.shields.io/badge/Waveform-wavesurfer.js%20v7-71804A.svg)](https://wavesurfer.xyz/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Deployment](https://img.shields.io/badge/Deploy-Render%20%2B%20Vercel-000000.svg)](./DEPLOYMENT.md)

> **Audixa** is a local-first and cloud-deployable full-stack web application built for fast, accurate speech transcription, synchronized audio playback, intelligent hybrid chapter generation, and multi-format subtitle exports.  
> Built with **Flask**, **faster-whisper (`small`, INT8)**, **FFmpeg/FFprobe**, **SQLite3**, **wavesurfer.js v7**, and styled in a refined **Warm Cream & Olive** productivity design system.

---

## 🌐 Quick Browser Links

* **Public Online Website (Vercel + Cloudflare Tunnel):** [https://audixa-jet.vercel.app](https://audixa-jet.vercel.app)  
  *(Active whenever the host Windows laptop is awake, online, and running the isolated port `5001` demo backend + Cloudflare Quick Tunnel.)*
* **Local Offline Application (College Viva Ready):** [http://127.0.0.1:5000](http://127.0.0.1:5000)
* **GitHub Repository:** [https://github.com/dakshvrajput007mv-create/Audixa](https://github.com/dakshvrajput007mv-create/Audixa)
* **Automated Startup & Deployment Guide:** [DEPLOYMENT.md](./DEPLOYMENT.md)

---

## 🌟 Key Features

### 1. Focused Upload Portal (`/`)
* **Drag-and-Drop Audio/Video Ingestion:** Supports `.mp3`, `.wav`, `.m4a`, `.mp4`, `.aac`, `.flac`, and `.ogg` up to **100 MiB** and **60 minutes**, validated with `ffprobe`.
* **Language Options:** `Auto-detect (Hinglish / Mixed)`, `English`, `Hindi`, `Hinglish (experimental)`, and `Marathi`.
* **Two Optimized Processing Modes:**
  * **General (Speech, Podcast, Lecture, etc.):** `beam_size=1`, `best_of=1`, `temperature=0.0`, `condition_on_previous_text=False`, Silero VAD (`750 ms`), `word_timestamps=False` + 50 ms RMS boundary trimming (~4× faster than baseline on CPU INT8 with intact pause accuracy).
  * **Song / Lyrics (Vocals & Music):** `beam_size=5`, `best_of=1`, `temperature=0.0`, `condition_on_previous_text=False`, VAD disabled to preserve music-backed vocals.
* **Live 4-Stage Processing Tracker:** Real XHR upload progress, server-driven stage timeline (`Preparing recording` → `Transcribing audio` → `Generating chapters` → `Preparing workspace`), live elapsed clock, and dynamic ETA.

### 2. Three-Panel Synchronized Transcript & Chapter Workspace (`/editor/<id>`)
* **Interactive Waveform Player:** Powered by locally vendored **WaveSurfer.js v7** (with native `<audio>` fallback), pre-computed normalized NumPy peaks, clickable chapter ticks, skip `±15 s`, playback speed (`0.75×`–`2.0×`), mute/volume, keyboard shortcuts (`Space`, `←`/`→`), and HTTP `206` byte-range audio streaming.
* **Intelligent Hybrid Chapter Generator:** Combines TF-IDF cosine vocabulary shifts across ~20–40 s transcript windows with pause-gap scores (`>= 1.5 s`), transition cues, duration-aware spacing, and descriptive bigram/unigram titles across English, Hindi (Devanagari), Hinglish, and Marathi. Song mode applies conservative vocal-break and repetition heuristics.
* **Document-Style Editable Transcript:** Click-to-seek timestamps, live playback highlighting & follow toggle, Unicode-safe search with Next/Prev match stepping, inline editing (`Ctrl+Enter` apply), manual chapter authoring/renaming, and atomic SQLite persistence.
* **Six Deterministic Exports:** Plain Text (`.txt`), SubRip Subtitles (`.srt`), WebVTT (`.vtt`), Markdown Notes (`.md`), Structured JSON (`.json`), and YouTube Timestamps (`00:00 Title`).

---

## 🎨 Design System: Warm Cream & Olive Studio

Audixa uses an intentional, clean productivity palette designed for long-form reading and audio review:

| Token | Hex | Purpose |
| :--- | :--- | :--- |
| **Page Canvas** | `#F7F5EB` | Warm cream workspace background |
| **Card Surface** | `#FCFBF7` | Off-white elevated cards and editor panels |
| **Primary Accent** | `#71804A` | Olive buttons, waveform progress, active indicators |
| **Active Tint** | `#E5ECD8` | Soft sage highlight for active transcript/chapter rows |
| **Primary Ink** | `#192B16` | High-contrast readable body & heading typography |

---

## 🛠️ Architecture & Tech Stack

```
┌───────────────────────────┐        HTTPS + X-Audixa-Session        ┌────────────────────────────────────┐
│  Audixa Static Frontend   │ ─────────────────────────────────────► │   Flask + Gunicorn Backend (wsgi)  │
│  Vercel / Local Flask SSR │ ◄───────────────────────────────────── │   Render Docker / Local Offline    │
└───────────────────────────┘   JSON / Signed ?mt= 206 Byte-Range    └───────────┬────────────────────────┘
                                                                                 │
                     ┌───────────────────────────────────────────────────────────┼──────────────────────────┐
                     ▼                                                           ▼                          ▼
     ┌───────────────────────────────┐                           ┌──────────────────────────┐  ┌─────────────────────────┐
     │   Speech & Audio Pipeline     │                           │  Hybrid Chapter Engine   │  │  SQLite3 & Media Store  │
     │ FFmpeg + Vectorized NumPy PCM │                           │ TF-IDF Shifts + Pauses + │  │ WAL + FK Cascade + Safe │
     │ Faster-Whisper small (INT8)   │                           │   Bigram Title Picker    │  │ SHA-256 Result Caching  │
     └───────────────────────────────┘                           └──────────────────────────┘  └─────────────────────────┘
```

| Layer | Component | Description |
| :--- | :--- | :--- |
| **Backend Web & Queue** | Python 3.12 + Flask 3.1 + Gunicorn | REST API, HMAC session isolation, scoped media URLs, CORS, rate limits, `ThreadPoolExecutor(max_workers=1)` |
| **Speech AI Engine** | `faster-whisper 1.2.1` (`ctranslate2 4.9.1`) | Hardware-aware CUDA/CPU `int8` inference (`cpu_threads=min(4, cores)`), startup warm-up (`prewarm_model`) |
| **Audio Standardization** | FFmpeg / FFprobe + NumPy | Single-decode 16 kHz mono PCM WAV, vectorized `np.maximum.reduceat` peaks, `.mp3` direct playback reuse |
| **Database** | SQLite3 (`WAL`, `ON DELETE CASCADE`) | Atomic transcript completion, per-session history scoping, interrupted-job recovery |
| **Frontend** | HTML5 + CSS3 + Vanilla ES Modules | Shared `templates/` + `static/` synced into `frontend/` for static Vercel hosting |

---

## 🚀 Quickstart & Local Offline Installation (Windows PowerShell)

1. **Verify FFmpeg and FFprobe are on `PATH`:**
   ```powershell
   ffmpeg -version
   ffprobe -version
   ```
2. **Create `.venv` and install pinned dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. **Download the Faster-Whisper `small` model once (requires internet once):**
   ```powershell
   .\.venv\Scripts\python.exe scripts\setup_model.py
   ```
4. **Launch Audixa completely offline:**
   ```powershell
   .\run.bat
   ```
   *(Or run `.\.venv\Scripts\python.exe app.py` directly)* and open **[http://127.0.0.1:5000](http://127.0.0.1:5000)**.

---

## 🧪 Automated Testing

Run the full automated suite (chapter generation, database transactions, 6 exports, upload validation, real Whisper MP3/MP4 inference, hardware fallback, cache-hit bypass, 2-visitor session isolation, CORS, and rate limits):

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Latest verified result: **36 passed** (`0 failed`). See [docs/TEST_RESULTS.md](./docs/TEST_RESULTS.md) for hardware baselines and before/after benchmarks.

---

## ☁️ Automated Public Demo & Deployment (Vercel + Cloudflare Tunnel)

Audixa hosts its static UI at **[https://audixa-jet.vercel.app](https://audixa-jet.vercel.app)** on Vercel Hobby while streaming real Faster-Whisper `small` CPU `int8` inference over HTTPS from the Windows laptop (`127.0.0.1:5001` Waitress WSGI, isolated `demo_data/`). Full automation, Task Scheduler setup, recovery rules, and troubleshooting are documented in **[DEPLOYMENT.md](./DEPLOYMENT.md)**.

* **Backup Manual Controls:** `START_AUDIXA_ONLINE.bat`, `STOP_AUDIXA_ONLINE.bat`, and `CHECK_AUDIXA_STATUS.bat` manage only the port `5001` online demo (`http://127.0.0.1:5000` stays separate).
* **Frontend Hosting (`frontend/`):** Static HTML/CSS/JS synced via `scripts/build_frontend.py` and built on Vercel (`Root Directory: frontend`, `Framework: Other`, `Build Command: node build.mjs`, `Output Directory: dist`).
* **Optional Linux Container (`Dockerfile` / `render.yaml`):** Ready for Render Standard (`2 GB` RAM + `/data` disk) if migrating off the laptop later.

---

## 📡 REST API Reference

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Container liveness & model initialization status |
| `GET` | `/ready` | Readiness check (`200` when SQLite + Whisper are loaded) |
| `POST` | `/api/session` | Bootstrap anonymous signed visitor session (`X-Audixa-Session`) |
| `POST` | `/upload` | Upload audio/video (`mp3`, `wav`, `mp4`, `m4a`, `aac`, `flac`, `ogg`) |
| `GET` | `/api/status/<id>` | Poll stage progress, elapsed time, ETA, and terminal state |
| `POST` | `/api/retry/<id>` | Re-transcribe existing recording with updated language/mode |
| `GET` | `/api/transcript/<id>` | Fetch transcript segments, chapters, peaks, and short-lived `audio_url` |
| `PUT` | `/api/transcript/<id>` | Persist inline transcript segment edits |
| `DELETE` | `/api/transcript/<id>` | Delete owned recording and cascade cleanup |
| `GET` | `/api/audio/<id>` | HTTP `206` byte-range audio streaming (session or scoped `?mt=`) |
| `PUT` | `/api/chapters/<id>` | Save manual chapter edits and sorted boundaries |
| `POST` | `/api/chapters/<id>/regenerate` | Regenerate chapters from the latest saved transcript |
| `GET` | `/api/export/<id>/<fmt>` | Download `.txt`, `.srt`, `.vtt`, `.md`, `.json`, or `youtube` export |
| `GET` | `/api/history` | List recent recordings belonging to the active visitor session |

---

## 📁 Repository Directory Structure

```
Audixa/
├── app.py                     # Flask app factory, API routes, worker queue & startup cleanup
├── wsgi.py                    # Production Gunicorn WSGI entrypoint
├── security.py                # HMAC session tokens, scoped media URLs, rate limits & CORS
├── transcriber.py             # Hardware-aware Faster-Whisper engine & safe caching
├── audio_processor.py         # FFprobe validation, single-decode PCM/peaks & media cache
├── chapters.py                # Multilingual TF-IDF hybrid chapter & song-section engine
├── db.py                      # SQLite3 persistence & migration layer
├── exporter.py                # Deterministic TXT/SRT/VTT/MD/JSON/YouTube exporters
├── requirements.txt           # Production & local Python dependencies (incl. Gunicorn)
├── Dockerfile                 # Linux Python 3.12 + FFmpeg + Gunicorn container image
├── .dockerignore              # Container build context exclusions
├── .gitignore                 # Git exclusions for secrets, DBs, weights, media & dist
├── .env.example               # Safe environment variable template
├── render.yaml                # Render Docker Web Service + Persistent Disk blueprint
├── DEPLOYMENT.md              # Step-by-step Render, Vercel, security & cost guide
├── README.md                  # Project overview, local setup & API reference
├── run.bat                    # Windows one-click offline launcher
├── templates/                 # Flask Jinja templates (localhost SSR)
├── static/                    # Shared CSS, ES modules & vendored WaveSurfer v7
├── frontend/                  # Vercel static deployment root (build.mjs, vercel.json, assets/)
├── scripts/                   # Model setup, frontend sync & Docker entrypoint helpers
├── tests/                     # 36 automated tests (chapters, DB, exports, jobs, upload, security)
└── docs/                      # Viva guide and benchmark/test results
```

---

## 📄 License

This project is licensed under the **MIT License** — see [`static/vendor/LICENSE`](./static/vendor/LICENSE) for WaveSurfer.js third-party attribution.
