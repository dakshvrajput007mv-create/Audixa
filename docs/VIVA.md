# Audixa — Viva Preparation & Architecture Guide

## 1. Project Overview

**Audixa** is a local-only Audio / Podcast Transcript & Chapter Marker web application built with **Python 3.12**, **Flask/Jinja2**, **SQLite3**, **FFmpeg/FFprobe**, **Faster-Whisper (`small`, hardware-aware CUDA/CPU `int8`)**, **vanilla HTML/CSS/JS**, and locally vendored **WaveSurfer v7**.

It converts uploaded audio or video files into time-aligned transcripts and topic-aware chapter markers without cloud APIs, user accounts, or external CDNs.

## 2. Module-by-Module Explanation

- **`app.py`** — Flask application factory, configuration (`127.0.0.1:5000`, 100 MiB limit, 3-job queue cap), REST routes, `ThreadPoolExecutor(max_workers=1)` single background worker, startup model warm-up (`prewarm_model`), startup interrupted-job recovery, pre-decode cache check (`has_cached_transcript` -> `skip_analysis_on_cache_hit`), and `elapsed_seconds` / `eta_seconds` status reporting.
- **`audio_processor.py`** — Computes source SHA-256 hashes, validates uploads with `ffprobe`, converts the first audio track to 16 kHz mono 16-bit PCM WAV (`analysis.wav`), computes 2,000–6,000 normalized peaks via vectorized `np.maximum.reduceat` while returning an in-memory `float32` array for Whisper (`compute_peaks_and_float32_from_wav`), checks exact digital silence, reuses `.mp3` sources directly, and caches media peaks/playback under `data/cache/media/` so repeat cache hits skip FFmpeg altogether.
- **`transcriber.py`** — Detects CUDA vs. CPU support (`detect_hardware_profile`) with safe CPU `int8` fallback (`cpu_threads=min(4, os.cpu_count() or 1)`). Runs a 0.5 s dummy warm-up (`prewarm_model`) at startup. Uses fast speech decoding (`beam_size=1`, `best_of=1`, `temperature=0.0`, `condition_on_previous_text=False`, Silero VAD `750 ms`, `word_timestamps=False`) plus 50 ms RMS boundary trimming (`_refine_segment_bounds`), dedicated `Song / Lyrics` decoding (`beam_size=5`, `vad_filter=False`, `condition_on_previous_text=False`), and SHA-256 + `TRANSCRIBE_CONFIG_VERSION="p3-v1"` safe caching.
- **`chapters.py`** — Hybrid chapter-generation engine combining normalized multilingual tokenization (English, Hindi, Hinglish, Marathi), TF-IDF cosine vocabulary shifts across ~20–40 s windows, pause-gap scores (`>= 1.5 s`), explicit transition cues, duration-aware spacing, descriptive bigram/unigram titles, and dedicated `Song / Lyrics` section detection.
- **`db.py`** — Manages SQLite3 connections (`PRAGMA foreign_keys = ON`, `WAL`, `busy_timeout = 5000`), schema (`transcripts`, `segments`, `chapters` with `ON DELETE CASCADE`), atomic completion, scoped segment updates, chapter replacement, and history queries.
- **`exporter.py`** — Deterministic UTF-8 serializers for `txt`, `srt`, `vtt`, `md`, `json`, and `youtube`.
- **`templates/index.html` & `static/js/upload.js`** — Warm Cream & Olive landing & live processing view with XHR upload progress, stage timeline, live clock/ETA, and 400 ms completion polling.
- **`templates/editor.html` & `static/js/editor.js`** — Sticky left WaveSurfer v7 player, chapter markers panel, and document-style searchable/editable transcript workspace.

## 3. Simple Viva Explanation of Our Optimizations & Chapter Algorithm

### Performance Optimizations (Why Audixa Is ~4× Faster Without Losing Accuracy)
> "Instead of switching to a weaker `tiny` or `base` model or losing sentence boundaries with CPU batching, we kept the accurate multilingual Whisper `small` model and eliminated redundant decoding and quadratic decoder carry-over."

1. **Hardware-aware threads + safe CUDA/CPU fallback:** `detect_hardware_profile()` uses GPU `int8_float16`/`float16` if CUDA is working and falls back cleanly to CPU `int8` with 4 threads (benchmarking showed 4 threads avoids E-core/OpenMP contention on this 12-thread hybrid Intel CPU).
2. **`condition_on_previous_text=False` + `best_of=1` + `temperature=0.0`:** Disabling cross-window auto-conditioning prevents the decoder from re-seeding long prompt tokens and hallucination loops across 30 s chunks, cutting 60 s speech inference from ~28.5 s down to ~6.7 s (**4× faster**) with identical `4.81%` WER.
3. **`word_timestamps=False` + 50 ms RMS boundary trimming:** Avoids expensive token-level DTW cross-attention alignment while keeping exact segment pause gaps intact for synchronized highlighting and chapter detection.
4. **Zero-duplicate audio & cache-hit FFmpeg bypass:** `prepare_audio()` decodes the audio array once in NumPy for both waveform peaks and Whisper (`pcm_float32`), and `has_cached_transcript()` skips both FFmpeg and Whisper on repeated identical uploads (`~0.11–0.44 s`).

### Hybrid Chapter Algorithm
> "We compare the vocabulary of nearby transcript sections and combine changes in subject with pauses to suggest meaningful chapter boundaries."

- **Why not pauses alone?** Speakers pause without changing topic and change topics without long pauses.
- **How it works:** Filters multilingual filler/stop words from adjacent ~20–40 s windows, scores TF-IDF cosine shift + pause gap + transition cues, applies duration spacing, and picks top unigrams/bigrams as chapter titles.

## 4. Live Viva Demo Script

1. **Launch offline-ready server:** Run `.\run.bat` and open `http://127.0.0.1:5000`.
2. **Upload & transcribe live (~7 s):** Select `samples\demo_multitopic_podcast.wav`, pick `English`, keep `Speech / Podcast`, and click **Generate Transcript & Chapters**. Show real stages, elapsed clock, and rapid transition to `/editor/<id>`.
3. **Demonstrate 3-panel synchronization:** Play audio (`Space`), click waveform ticks, click a transcript timestamp, and click a chapter marker to show synchronized playback and active highlights.
4. **Search, edit, and persist:** Search a term, step through matches, edit a line, click **Save**, and reload (`F5`) to show SQLite persistence.
5. **Chapters & Export:** Add a chapter, save, and export `.SRT` or YouTube chapters.
6. **Saved long recording:** Open the preserved `Ramayana English Dub Trailer (2026).mp3` recording from **Recent Recordings**.

## 5. Essential Viva Q&A

- **AI Model:** Pretrained multilingual **Whisper Small** executed locally via **faster-whisper** (CTranslate2 `int8` quantization on CPU / automatic CUDA `int8_float16` or `float16` fallback).
- **Why reject `tiny`, `base`, and `BatchedInferencePipeline`?**
  - `base` was faster numerically (`2.66–3.25 s`) but corrupted Indian proper nouns (`"first bomb"`, `"Gighai"`, `"Viksail"` on the Ramayana trailer) and is weaker on Hindi/Marathi.
  - `BatchedInferencePipeline` on CPU merged 46 sentence segments into 9 coarse ~20 s blocks on a 3-minute recording, spiked Peak RAM to `1,641.7 MB` at `batch_size=8`, and ran slower (`45.5–61.7 s`) than unbatched `small` with `condition_on_previous_text=False` (`20.8 s`, `706 MB` RAM).
- **Why SQLite?** Lightweight, zero-configuration local relational database with foreign-key cascading deletes and transactional consistency.
- **Limitations:** Degrades with heavy background noise, overlapping speakers, strong accents, or loud instrumentals during singing; diarization and desktop installer packaging remain future work.
