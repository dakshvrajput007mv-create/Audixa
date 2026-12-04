"""Hardware-aware Faster-Whisper inference engine, prewarm, RMS trimming, and safe caching."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import uuid
import wave
from pathlib import Path
from typing import Any, Callable

import ctranslate2
import numpy as np
from faster_whisper import WhisperModel

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL_DIR = PROJECT_ROOT / "models" / "small"
DEFAULT_CACHE_DIR = PROJECT_ROOT / "data" / "cache"
MODEL_IDENTIFIER = "faster-whisper-small"
TRANSCRIBE_CONFIG_VERSION = "p3-v1"

ALLOWED_LANGUAGES = {"auto", "en", "hi", "hinglish", "mr"}
ALLOWED_MODES = {"speech", "song"}

_model_lock = threading.Lock()
_cached_model: WhisperModel | None = None
_cached_model_dir: Path | None = None
_cached_hw_profile: dict[str, Any] | None = None
_model_initializing: bool = False
_model_error: str | None = None


class ModelMissingError(RuntimeError):
    """Raised when local Faster-Whisper model weights are missing."""


def resolve_model_dir() -> Path:
    """Resolve model directory from AUDIXA_MODEL_DIR or MODEL_CACHE_DIR env variables."""
    explicit = os.environ.get("AUDIXA_MODEL_DIR", "").strip()
    if explicit:
        return Path(explicit)
    cache_root = os.environ.get("MODEL_CACHE_DIR", "").strip()
    if cache_root:
        candidate = Path(cache_root)
        if (candidate / "model.bin").is_file() or candidate.name == "small":
            return candidate
        return candidate / "small"
    return DEFAULT_MODEL_DIR


def check_model_files(model_dir: Path = DEFAULT_MODEL_DIR) -> bool:
    """Verify that local Faster-Whisper model files exist on disk."""
    return model_dir.is_dir() and (model_dir / "model.bin").is_file()


def ensure_model_files(model_dir: Path = DEFAULT_MODEL_DIR, auto_download: bool = False) -> bool:
    """Ensure model weights exist locally, seeding from bundled weights or downloading once."""
    if check_model_files(model_dir):
        return True
    if model_dir != DEFAULT_MODEL_DIR and check_model_files(DEFAULT_MODEL_DIR):
        import shutil

        model_dir.parent.mkdir(parents=True, exist_ok=True)
        logger.info("Seeding model weights from %s to persistent cache %s...", DEFAULT_MODEL_DIR, model_dir)
        shutil.copytree(DEFAULT_MODEL_DIR, model_dir, dirs_exist_ok=True)
        return check_model_files(model_dir)
    if not auto_download:
        return False
    from faster_whisper.utils import download_model

    model_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading Faster-Whisper 'small' model weights to %s...", model_dir)
    download_model("small", output_dir=str(model_dir))
    return check_model_files(model_dir)


def detect_hardware_profile() -> dict[str, Any]:
    """Detect best supported CTranslate2 inference device and compute_type."""
    raw_threads = os.environ.get("AUDIXA_CPU_THREADS", "").strip()
    if raw_threads.isdigit() and int(raw_threads) >= 1:
        cpu_threads = min(8, int(raw_threads))
    else:
        cpu_threads = min(4, os.cpu_count() or 1)
    try:
        if ctranslate2.get_cuda_device_count() > 0:
            cuda_types = ctranslate2.get_supported_compute_types("cuda")
            if "int8_float16" in cuda_types:
                return {"device": "cuda", "compute_type": "int8_float16", "cpu_threads": cpu_threads}
            if "float16" in cuda_types:
                return {"device": "cuda", "compute_type": "float16", "cpu_threads": cpu_threads}
    except Exception as exc:
        logger.info("CUDA unavailable (%s); using CPU INT8.", exc)

    return {"device": "cpu", "compute_type": "int8", "cpu_threads": cpu_threads}


def get_model_status(model_dir: Path = DEFAULT_MODEL_DIR) -> dict[str, Any]:
    """Return current Whisper model availability and initialization state."""
    return {
        "model_id": MODEL_IDENTIFIER,
        "model_files_present": check_model_files(model_dir),
        "model_loaded": _cached_model is not None,
        "model_initializing": _model_initializing,
        "model_error": _model_error,
        "hardware_profile": _cached_hw_profile or detect_hardware_profile(),
    }


def get_model(model_dir: Path = DEFAULT_MODEL_DIR, auto_download: bool = False) -> WhisperModel:
    """Load and cache a single hardware-aware Faster-Whisper model instance with CPU fallback."""
    global _cached_model, _cached_model_dir, _cached_hw_profile, _model_initializing, _model_error
    if not ensure_model_files(model_dir, auto_download=auto_download):
        raise ModelMissingError(
            "Local Whisper model files are missing. "
            "Run: .\\.venv\\Scripts\\python.exe scripts\\setup_model.py"
        )

    with _model_lock:
        if _cached_model is None or _cached_model_dir != model_dir:
            _model_initializing = True
            _model_error = None
            profile = detect_hardware_profile()
            try:
                logger.info(
                    "Loading Faster-Whisper model from %s (%s, %s, threads=%d)",
                    model_dir,
                    profile["device"],
                    profile["compute_type"],
                    profile["cpu_threads"],
                )
                _cached_model = WhisperModel(
                    str(model_dir),
                    device=profile["device"],
                    compute_type=profile["compute_type"],
                    num_workers=1,
                    cpu_threads=profile["cpu_threads"],
                    local_files_only=True,
                )
                _cached_hw_profile = profile
            except Exception as exc:
                if profile["device"] != "cpu":
                    logger.warning("GPU init failed (%s); falling back to CPU INT8.", exc)
                    fallback = {"device": "cpu", "compute_type": "int8", "cpu_threads": profile["cpu_threads"]}
                    try:
                        _cached_model = WhisperModel(
                            str(model_dir),
                            device="cpu",
                            compute_type="int8",
                            num_workers=1,
                            cpu_threads=fallback["cpu_threads"],
                            local_files_only=True,
                        )
                        _cached_hw_profile = fallback
                    except Exception as cpu_exc:
                        _model_error = str(cpu_exc)
                        raise
                else:
                    _model_error = str(exc)
                    raise
            finally:
                _model_initializing = False
            _cached_model_dir = model_dir
        return _cached_model


def prewarm_model(model_dir: Path = DEFAULT_MODEL_DIR, auto_download: bool = False) -> None:
    """Load model weights and execute a tiny warm-up pass to initialize CTranslate2 kernels."""
    global _model_initializing, _model_error
    _model_initializing = True
    try:
        model = get_model(model_dir, auto_download=auto_download)
        dummy = np.zeros(8000, dtype=np.float32)  # 0.5s silent warm-up
        segs_iter, _ = model.transcribe(
            dummy,
            task="transcribe",
            language="en",
            beam_size=1,
            best_of=1,
            temperature=0.0,
            word_timestamps=False,
            vad_filter=False,
            condition_on_previous_text=False,
        )
        for _ in segs_iter:
            pass
        _model_error = None
    except Exception as exc:
        _model_error = str(exc)
        raise
    finally:
        _model_initializing = False


def resolve_whisper_language(requested_language: str) -> str | None:
    """Map UI language selection to Faster-Whisper language parameter."""
    if requested_language == "auto":
        return None
    if requested_language == "hinglish":
        return "hi"
    if requested_language in {"en", "hi", "mr"}:
        return requested_language
    raise ValueError(f"Unsupported language option: {requested_language}")


def load_pcm16_wav_as_float32(audio_path: Path) -> np.ndarray:
    """Load a 16 kHz mono 16-bit PCM WAV file into a normalized float32 numpy array."""
    with wave.open(str(audio_path), "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2 or wf.getframerate() != 16000:
            raise ValueError("Expected 16 kHz mono 16-bit PCM WAV for inference.")
        raw = wf.readframes(wf.getnframes())
    if not raw:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _refine_segment_bounds(
    audio: np.ndarray,
    start: float,
    end: float,
    max_duration: float,
    sample_rate: int = 16000,
    rms_threshold: float = 0.005,
) -> tuple[float, float]:
    """Trim dead silence at segment boundaries via 50ms RMS energy so pauses stay intact."""
    hop = 800  # 50 ms at 16 kHz
    i0 = max(0, int(start * sample_rate))
    i1 = min(len(audio), int(end * sample_rate))
    seg_audio = audio[i0:i1]
    n_frames = len(seg_audio) // hop
    if n_frames <= 2:
        return start, end

    frames = seg_audio[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    active = np.where(rms > rms_threshold)[0]
    if len(active) == 0:
        return start, end

    pad = 0.10
    new_start = max(start, start + float(active[0]) * 0.05 - pad)
    new_end = min(max_duration, end, start + float(active[-1] + 1) * 0.05 + pad)
    if new_end <= new_start:
        return start, end
    return new_start, new_end


def _is_suspect_segment(
    seg: Any,
    text: str,
    recent_texts: list[str],
) -> bool:
    """Flag diagnostic review signals without discarding valid choruses or quiet speech."""
    no_speech_prob = getattr(seg, "no_speech_prob", 0.0) or 0.0
    avg_logprob = getattr(seg, "avg_logprob", 0.0) or 0.0
    compression_ratio = getattr(seg, "compression_ratio", 1.0) or 1.0

    if no_speech_prob > 0.65:
        return True
    if avg_logprob < -1.15:
        return True
    if compression_ratio > 2.4:
        return True
    normalized = text.casefold()
    if len(recent_texts) >= 2 and normalized == recent_texts[-1] == recent_texts[-2]:
        return True
    return False


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a media file in streaming 1 MiB blocks."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def build_cache_key(
    content_hash: str,
    requested_language: str,
    mode: str,
) -> str:
    """Include hash, language, mode, model ID, inference profile, and version in cache key."""
    beam = 5 if mode == "song" else 1
    vad = "novad" if mode == "song" else "vad750"
    return f"{content_hash}_{requested_language}_{mode}_{MODEL_IDENTIFIER}_b{beam}_{vad}_{TRANSCRIBE_CONFIG_VERSION}"


def has_cached_transcript(
    cache_dir: Path | None,
    content_hash: str | None,
    requested_language: str,
    mode: str,
) -> bool:
    """Return True if a valid transcript cache entry exists for these exact settings."""
    if cache_dir is None or not content_hash:
        return False
    cache_path = cache_dir / f"{build_cache_key(content_hash, requested_language, mode)}.json"
    return _load_cached_result(cache_path) is not None


def _load_cached_result(cache_path: Path) -> tuple[list[dict[str, Any]], str | None] | None:
    if not cache_path.is_file():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        if payload.get("config_version") != TRANSCRIBE_CONFIG_VERSION:
            return None
        segs = payload.get("segments")
        if not isinstance(segs, list):
            return None
        fresh_segments = [
            {
                "id": str(uuid.uuid4()),
                "start": float(s["start"]),
                "end": float(s["end"]),
                "text": str(s["text"]),
                "review": bool(s.get("review", False)),
            }
            for s in segs
        ]
        return fresh_segments, payload.get("detected_language")
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def _save_cached_result(
    cache_path: Path,
    segments: list[dict[str, Any]],
    detected_language: str | None,
    requested_language: str,
    mode: str,
) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "config_version": TRANSCRIBE_CONFIG_VERSION,
            "model_id": MODEL_IDENTIFIER,
            "requested_language": requested_language,
            "mode": mode,
            "detected_language": detected_language,
            "segments": [
                {
                    "start": s["start"],
                    "end": s["end"],
                    "text": s["text"],
                    "review": bool(s.get("review", False)),
                }
                for s in segments
            ],
        }
        cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        logger.warning("Could not write transcription cache file: %s", exc)


def transcribe_audio(
    audio_path: Path,
    requested_language: str,
    mode: str,
    duration: float,
    model_dir: Path = DEFAULT_MODEL_DIR,
    on_segment_progress: Callable[[float], None] | None = None,
    cache_dir: Path | None = None,
    use_cache: bool = True,
    pcm_audio: np.ndarray | None = None,
    content_hash: str | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Run hardware-aware Faster-Whisper inference (with safe cache) and return validated segments."""
    if requested_language not in ALLOWED_LANGUAGES:
        raise ValueError(f"Unsupported language: {requested_language}")
    if mode not in ALLOWED_MODES:
        raise ValueError(f"Unsupported mode: {mode}")

    cache_path: Path | None = None
    if use_cache and cache_dir is not None:
        effective_hash = content_hash or (compute_file_sha256(audio_path) if audio_path.is_file() else None)
        if effective_hash:
            cache_path = cache_dir / f"{build_cache_key(effective_hash, requested_language, mode)}.json"
            cached = _load_cached_result(cache_path)
            if cached is not None:
                logger.info("Using local transcript cache hit (%s, %s)", requested_language, mode)
                if on_segment_progress is not None and duration > 0:
                    on_segment_progress(duration * 0.95)
                return cached

    model = get_model(model_dir)
    song = mode == "song"
    whisper_lang = resolve_whisper_language(requested_language)

    # Measured optimal settings on CPU INT8:
    # - best_of=1, temperature=0.0, word_timestamps=False (with 50ms RMS trimming)
    # - condition_on_previous_text=False (cuts 60s speech 7.71s->5.26s, 3m 60.66s->20.57s, 5m 64.28s->32.53s)
    # - Silero VAD min_silence_duration_ms=750 for speech; VAD disabled + beam=5 for songs
    opts: dict[str, Any] = {
        "task": "transcribe",
        "language": whisper_lang,
        "beam_size": 5 if song else 1,
        "best_of": 1,
        "temperature": 0.0,
        "word_timestamps": False,
        "vad_filter": not song,
        "condition_on_previous_text": False,
    }
    if not song:
        opts["vad_parameters"] = {"min_silence_duration_ms": 750}

    loaded_pcm: np.ndarray | None = pcm_audio
    if loaded_pcm is None and audio_path.suffix.lower() == ".wav":
        loaded_pcm = load_pcm16_wav_as_float32(audio_path)

    audio_input: Any = loaded_pcm if loaded_pcm is not None else str(audio_path)
    segments_iter, info = model.transcribe(audio_input, **opts)
    detected_language = getattr(info, "language", None) or whisper_lang

    valid_segments: list[dict[str, Any]] = []
    recent_texts: list[str] = []
    max_duration = max(0.0, float(duration))

    for seg in segments_iter:
        raw_text = getattr(seg, "text", "") or ""
        text = " ".join(raw_text.split()).strip()
        if not text:
            continue

        start = float(getattr(seg, "start", 0.0))
        end = float(getattr(seg, "end", 0.0))
        if not (math.isfinite(start) and math.isfinite(end)):
            continue

        start = max(0.0, start)
        if end > max_duration:
            end = max_duration
        if end <= start:
            continue

        if loaded_pcm is not None:
            start, end = _refine_segment_bounds(loaded_pcm, start, end, max_duration)

        review = _is_suspect_segment(seg, text, recent_texts)
        recent_texts.append(text.casefold())
        if len(recent_texts) > 5:
            recent_texts.pop(0)

        valid_segments.append(
            {
                "id": str(uuid.uuid4()),
                "start": round(start, 3),
                "end": round(end, 3),
                "text": text,
                "review": review,
            }
        )

        if on_segment_progress is not None and max_duration > 0:
            on_segment_progress(end)

    valid_segments.sort(key=lambda s: (s["start"], s["end"]))

    if cache_path is not None and valid_segments:
        _save_cached_result(cache_path, valid_segments, detected_language, requested_language, mode)

    return valid_segments, detected_language
