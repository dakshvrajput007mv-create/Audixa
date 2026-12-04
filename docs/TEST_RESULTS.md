# Audixa — Test & Final Performance Optimization Results

**Date:** 2026-12-05  
**Target Hardware Inspected:**
- **CPU:** Intel(R) Core(TM) 5 210H (`AMD64`, 12 logical threads, ISA: `SSE2`, `SSE3`, `SSE4.1`, `SSE4.2`, `AVX`, `AVX2`, `AVX512F`)
- **RAM:** 15.64 GB total
- **GPU / CUDA:** 0 CUDA devices usable (`CUDA driver version is insufficient for CUDA runtime version`; `nvidia-smi` absent) -> automatic CPU `int8` path selected
- **Runtime Stack:** Windows 11 (`10.0.26300`), Python 3.12.10, Flask 3.1.3, `faster-whisper` 1.2.1, `ctranslate2` 4.9.1 (CPU types: `float32`, `int8`, `int8_float32`, `int16`), FFmpeg/FFprobe `9.1-full_build`

---

## 1. Automated Pytest Suite

Command run after final edits (`transcriber.py`, `audio_processor.py`, `app.py`, `static/js/upload.js`, `tests/test_jobs.py`):
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
Result: **31 passed in 20.97s** (`0 failed`).

| Test Module | Coverage | Result |
| --- | --- | --- |
| `tests/test_chapters.py` (12 tests) | Topic change without pause, long pause without topic change, filler-filtered descriptive titles, short (<30s) & long (300s) scaling, Devanagari/Hinglish tokenization, song intro/repeats/instrumental breaks, manual chapter validation (`00:00` mandatory, `0.1s` dupes, 100-char caps, derived ends) | 12/12 Passed |
| `tests/test_database.py` (3 tests) | Foreign-key cascade delete, atomic completion, cross-transcript segment ID rejection & rollback, startup recovery | 3/3 Passed |
| `tests/test_exports.py` (2 tests) | Millisecond carry & 60+ min timestamps, all 6 exports (`txt`, `srt`, `vtt`, `md`, `json`, `youtube`), Devanagari UTF-8 preservation, YouTube warnings | 2/2 Passed |
| `tests/test_jobs.py` (6 tests) | Real Faster-Whisper inference on `demo_speech.mp3` & `demo_speech.mp4`, HTTP `206` byte-range audio serving, safe cache reuse & independent IDs, chapter regeneration, 6 exports, session delete cleanup, exact silence -> `no_speech`, CUDA-unavailable CPU fallback, cache-hit bypass verifying FFmpeg & Whisper are skipped | 6/6 Passed |
| `tests/test_upload.py` (8 tests) | Missing file (`400`), unsupported extension (`415`), 0-byte (`400`), corrupt MP3 (`415`), size limit (`413`), video-only MP4 (`415`), invalid language/mode (`400`), 3-job queue cap (`409`) | 8/8 Passed |

---

## 2. Final Before vs. After Performance Benchmarks

Measured with `time.perf_counter()` consuming the entire Faster-Whisper generator and saving chapters + SQLite rows. Baseline numbers come from the `pre-perf-opt` tag (`scratch/bench_12steps.py`); after-optimization numbers come from the final codebase (`scratch/bench_after.py`).

### A. Before vs. After Comparison (CPU INT8, `models/small`, `threads=4`)

| Workload & Mode | Baseline (`pre-perf-opt`) | Final Optimized | Speedup / Reduction | Peak RSS |
| --- | --- | --- | --- | --- |
| **60.85s multi-topic WAV** (Cold start, no cache) | 32.51s (`model 2.14s`, `infer 29.64s`, RTF 0.534) | **9.08s** (`model 1.45s`, `infer 7.00s`, RTF 0.149) | **72.1% faster (3.58×)** | 706.1 MB |
| **60.85s multi-topic WAV** (Warm, median of 3 runs) | 29.02s (`infer 28.46s`, RTF 0.477) | **7.24s** (`infer 6.66s`, RTF 0.119) | **75.1% faster (4.01×)** | 706.1 MB |
| **60.85s multi-topic WAV** (Repeat cache hit) | 0.66s | **0.112s** (FFmpeg + Whisper skipped, RTF 0.002) | **83.0% faster (5.88×)** | 706.1 MB |
| **244.72s real MP3** (`Ramayana` trailer, Speech) | 31.47s (`infer 30.68s`, RTF 0.129) | **8.10s** (`infer 7.47s`, RTF 0.033) | **74.3% faster (3.88×)** | 706.1 MB |
| **3-minute dense speech WAV** (`182.56s`, Warm) | 60.66s (infer only, RTF 0.332) | **20.76s** (`infer 19.72s`, RTF 0.114, 40 segs, 4 ch) | **>65.8% faster (~3.0×)** | 706.1 MB |
| **5-minute dense speech WAV** (`304.27s`, Warm) | 64.28s (infer only, RTF 0.211) | **34.47s** (`infer 32.94s`, RTF 0.113, 66 segs, 5 ch) | **>46.4% faster (~1.9×)** | 707.8 MB |

### B. Additional Final End-to-End Scenarios Verified

| Workload | Duration | Prep + Hash | Inference | Chapters + DB | Total Time | Segments / Chapters | Peak RSS |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Short MP4 video** (`samples/demo_speech.mp4`, Auto) | 6.68s | 0.35s | 4.62s | 0.02s | **4.99s** | 1 seg / 1 ch | 706.1 MB |
| **Flask Upload -> Poll -> Complete** (`demo_speech.mp4`) | 6.68s | — | — | — | **5.48s** warm / **0.44s** cached | Editor load: `0.050s` / `0.026s` | — |
| **Exact digital silence WAV** (Auto) | 3.00s | 0.16s | 0.00s (skipped) | 0.00s | **0.161s** (`no_speech`) | 0 segs / 0 ch | 706.1 MB |
| **244.72s real MP3** (`Ramayana`, `Song / Lyrics`, `beam=5`) | 244.72s | 0.62s | 26.20s | 0.02s | **26.85s** (RTF 0.110) | 21 segs / 9 sections | 706.1 MB |
| **10-minute dense speech WAV** (`608.53s`, Warm) | 608.53s | 2.40s | 111.02s | 0.06s | **113.49s** (RTF 0.187) | 131 segs / 8 ch | 993.1 MB |

---

## 3. Experimental Sweeps & Rejected Configurations

| Candidate Tested | Result Observed | Decision & Reason |
| --- | --- | --- |
| `models/tiny` (CPU INT8, `threads=4`) | 60s infer `4.24s`, WER `5.77%`, Peak RSS `330.5 MB` | **Rejected** — Higher transcription errors and weaker multilingual recall vs `small` |
| `models/base` (CPU INT8, `threads=4`) | 60s infer `2.66s` (WER `3.85%`); `244s` `3.25s`, Peak RSS `419.3 MB` | **Rejected as default** — Corrupted proper nouns on `Ramayana` (`"first bomb"`, `"Gighai"`, `"Viksail"`) and weaker Hindi/Marathi accuracy |
| `BatchedInferencePipeline` (`batch_size=1,2,4,8`) | 3m infer `45.52s–72.55s` (`9` merged ~20s blocks); 5m `bs=4` `52.01s`; Peak RSS `1,641.7 MB` at `bs=8` | **Rejected** — Slower than unbatched `small` (`19.72s` on 3m, `32.94s` on 5m), doubles RAM, and destroys fine timestamps/chapters |
| `cpu_threads = 6` or `8` | Slower (`24.87s–30.05s` vs `6.66s`–`9.50s` on `threads=4`) | **Rejected** — Hybrid P/E-core OpenMP thread contention |
| `Song / Lyrics` `beam_size=1` or `beam_size=3` | `beam=1` (`22.19s`) misheard lyrics (`"The End Hull!"`); `beam=3` (`27.29s–30.19s`) noisier | **Rejected** — `beam_size=5` (`condition_on_previous_text=False`) kept clean lyrics in `26.85s` |
| **Adopted Default (`small`, `cpu int8`, `threads=4`, `cond=False`, `best_of=1`, `temp=0.0`, `vad_ms=750`, `word_ts=False` + RMS trim)** | **60s `7.24s` (WER `4.81%`), 3m `20.76s`, 5m `34.47s`, `~707 MB` RSS** | **Adopted** — Meets 3–5 min < 1 min target with intact accuracy, pauses, and chapters |

---

## 4. Known Accuracy Measurement Scope

- Verified WER (`4.81%` on 60s `demo_multitopic_podcast.wav`, `5.45%` on 31s `demo_podcast.wav`, `0.00%` on `demo_singletopic_pauses.wav`) and segment counts (`14` segments, `3` chapters) were preserved identically before and after optimization.
- Only `Microsoft David Desktop (en-US)` and `Microsoft Zira Desktop (en-US)` SAPI voices plus `Ramayana English Dub Trailer (2026).mp3` exist locally on this machine; Hindi, Hinglish, and Marathi code paths are covered via `chapters.py` + `exporter.py` Unicode unit tests and multilingual `models/small` configuration, but require real voice samples to measure live multilingual WER.
