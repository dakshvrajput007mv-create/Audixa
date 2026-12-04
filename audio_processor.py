"""Audio/video validation, single-decode FFmpeg pipeline, peak caching, and media path safety."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import uuid
import wave
from pathlib import Path
from typing import Any

import numpy as np

ALLOWED_EXTENSIONS = {".mp3", ".wav", ".mp4", ".m4a", ".aac", ".flac", ".ogg"}
MAX_FILE_BYTES = 100 * 1024 * 1024  # 100 MiB
MAX_DURATION_SECONDS = 60 * 60  # 60 minutes

FFPROBE_TIMEOUT_SECONDS = 30
FFMPEG_TIMEOUT_SECONDS = 300


class MediaValidationError(ValueError):
    """Raised when an uploaded media file fails validation or decoding."""

    def __init__(self, message: str, status_code: int = 415) -> None:
        super().__init__(message)
        self.status_code = status_code


class ExactSilenceError(Exception):
    """Raised when decoded PCM audio contains strictly zero signal energy."""


def is_valid_uuid(value: str) -> bool:
    """Return True if value is a valid canonical UUID string."""
    try:
        parsed = uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return str(parsed) == str(value).lower()


def resolve_media_dir(media_root: Path, transcript_id: str) -> Path:
    """Safely resolve data/media/<uuid> inside media_root without path traversal."""
    if not is_valid_uuid(transcript_id):
        raise ValueError("Invalid transcript ID.")
    root_resolved = media_root.resolve()
    target = (root_resolved / transcript_id).resolve()
    if target.parent != root_resolved:
        raise ValueError("Invalid media directory path.")
    return target


def is_allowed_extension(filename: str) -> bool:
    """Case-insensitive check for supported audio/video extensions."""
    return Path(filename).suffix.lower() in ALLOWED_EXTENSIONS


def find_source_file(media_dir: Path) -> Path | None:
    """Find the saved source.<ext> file inside a transcript's media folder."""
    if not media_dir.is_dir():
        return None
    for entry in media_dir.iterdir():
        if entry.is_file() and entry.name.startswith("source."):
            return entry
    return None


def compute_source_sha256(path: Path) -> str:
    """Compute SHA-256 digest of source media for transcript and peak caching."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def probe_audio(input_path: Path) -> float:
    """Validate audio stream presence and finite duration <= 60 minutes via ffprobe."""
    if not input_path.is_file() or input_path.stat().st_size <= 0:
        raise MediaValidationError("Uploaded file is empty.", status_code=400)

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(input_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=FFPROBE_TIMEOUT_SECONDS,
            check=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("FFprobe is not installed or not available on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaValidationError("Media inspection timed out.", status_code=415) from exc
    except subprocess.CalledProcessError as exc:
        raise MediaValidationError(
            "Unable to decode media file. Check that the file is a valid audio or video recording.",
            status_code=415,
        ) from exc

    try:
        info = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaValidationError("Media metadata could not be parsed.", status_code=415) from exc

    streams = info.get("streams") or []
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not audio_streams:
        raise MediaValidationError(
            "No audio track found in the uploaded file.",
            status_code=415,
        )

    raw_duration = audio_streams[0].get("duration") or (info.get("format") or {}).get("duration")
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise MediaValidationError(
            "Media duration could not be determined or is non-finite.",
            status_code=415,
        ) from exc

    if not math.isfinite(duration) or duration <= 0:
        raise MediaValidationError(
            "Media duration must be finite and greater than zero.",
            status_code=415,
        )

    if duration > MAX_DURATION_SECONDS:
        raise MediaValidationError(
            "Recording exceeds the 60-minute duration limit.",
            status_code=400,
        )

    return round(duration, 3)


def convert_to_analysis_wav(input_path: Path, analysis_wav_path: Path) -> None:
    """Convert first audio track to 16 kHz mono 16-bit PCM WAV without trimming silence."""
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        str(input_path),
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(analysis_wav_path),
    ]
    try:
        subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=FFMPEG_TIMEOUT_SECONDS,
            check=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("FFmpeg is not installed or not available on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaValidationError("Audio conversion timed out.", status_code=415) from exc
    except subprocess.CalledProcessError as exc:
        raise MediaValidationError(
            "Audio conversion failed. The file may be corrupted or use an unsupported codec.",
            status_code=415,
        ) from exc

    if not analysis_wav_path.is_file() or analysis_wav_path.stat().st_size <= 44:
        raise MediaValidationError("Decoded audio stream produced no samples.", status_code=415)


def convert_to_playback_mp3(analysis_wav_path: Path, playback_mp3_path: Path) -> None:
    """Encode browser-compatible mono 96 kbps MP3 from analysis.wav."""
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        str(analysis_wav_path),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "96k",
        str(playback_mp3_path),
    ]
    try:
        subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=FFMPEG_TIMEOUT_SECONDS,
            check=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("FFmpeg is not installed or not available on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaValidationError("Playback audio encoding timed out.", status_code=415) from exc
    except subprocess.CalledProcessError as exc:
        raise MediaValidationError("Failed to prepare browser playback audio.", status_code=415) from exc


def compute_peaks_and_float32_from_wav(
    analysis_wav_path: Path,
    peaks_json_path: Path,
) -> tuple[float, list[float], np.ndarray]:
    """Read analysis.wav ONCE into memory to compute peaks and return float32 PCM for Whisper."""
    with wave.open(str(analysis_wav_path), "rb") as wf:
        nchannels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()

        if nchannels != 1 or sampwidth != 2 or framerate <= 0 or nframes <= 0:
            raise MediaValidationError("Unexpected analysis WAV format.", status_code=415)

        raw = wf.readframes(nframes)

    samples_i16 = np.frombuffer(raw, dtype="<i2")
    abs_samples = np.abs(samples_i16.astype(np.int32))
    if int(abs_samples.max()) == 0:
        raise ExactSilenceError("Audio track contains exact digital silence.")

    wav_duration = nframes / float(framerate)
    target_buckets = max(2000, min(6000, int(round(wav_duration * 25))))
    bucket_count = min(nframes, target_buckets)

    # Vectorized bucket peak calculation over fixed split indices
    edges = np.linspace(0, nframes, bucket_count + 1, dtype=np.int64)
    bucket_peaks = np.maximum.reduceat(abs_samples, edges[:-1]) / 32768.0
    peaks = [round(float(min(1.0, p)), 4) for p in bucket_peaks]
    peaks_json_path.write_text(json.dumps(peaks), encoding="utf-8")

    pcm_float32 = samples_i16.astype(np.float32) / 32768.0
    return round(wav_duration, 3), peaks, pcm_float32


def compute_waveform_peaks(analysis_wav_path: Path, peaks_json_path: Path) -> tuple[float, list[float]]:
    """Compute 2,000-6,000 normalized peaks from analysis.wav and detect exact silence."""
    wav_duration, peaks, _ = compute_peaks_and_float32_from_wav(analysis_wav_path, peaks_json_path)
    return wav_duration, peaks


def prepare_audio(
    source_path: Path,
    media_dir: Path,
    cache_dir: Path | None = None,
    source_hash: str | None = None,
    skip_analysis_on_cache_hit: bool = False,
) -> dict[str, Any]:
    """Decode once, reuse peaks/playback caches when available, and return float32 audio for Whisper."""
    probed_duration = probe_audio(source_path)
    resolved_hash = source_hash or compute_source_sha256(source_path)

    analysis_wav = media_dir / "analysis.wav"
    playback_mp3 = media_dir / "playback.mp3"
    peaks_json = media_dir / "peaks.json"

    media_cache_dir = (cache_dir / "media") if cache_dir else None
    cached_peaks_file = (media_cache_dir / f"peaks_{resolved_hash}.json") if media_cache_dir else None
    cached_playback_file = (media_cache_dir / f"playback_{resolved_hash}.mp3") if media_cache_dir else None

    # Fast cache-hit media path: avoid FFmpeg decoding & encoding when cached peaks + playback exist.
    if (
        skip_analysis_on_cache_hit
        and cached_peaks_file is not None
        and cached_peaks_file.is_file()
        and (source_path.suffix.lower() == ".mp3" or (cached_playback_file is not None and cached_playback_file.is_file()))
    ):
        try:
            cached_payload = json.loads(cached_peaks_file.read_text(encoding="utf-8"))
            duration = float(cached_payload["duration"])
            peaks = cached_payload["peaks"]
            peaks_json.write_text(json.dumps(peaks), encoding="utf-8")
            if source_path.suffix.lower() == ".mp3":
                playback_file = source_path
            else:
                shutil.copy2(cached_playback_file, playback_mp3)  # type: ignore[arg-type]
                playback_file = playback_mp3
            return {
                "duration": duration,
                "analysis_wav": analysis_wav,
                "playback_file": playback_file,
                "peaks": peaks,
                "pcm_float32": None,
                "source_hash": resolved_hash,
            }
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            pass

    convert_to_analysis_wav(source_path, analysis_wav)
    wav_duration, peaks, pcm_float32 = compute_peaks_and_float32_from_wav(analysis_wav, peaks_json)
    duration = wav_duration if wav_duration > 0 else probed_duration

    if cached_peaks_file is not None:
        try:
            cached_peaks_file.parent.mkdir(parents=True, exist_ok=True)
            cached_peaks_file.write_text(
                json.dumps({"duration": duration, "peaks": peaks}),
                encoding="utf-8",
            )
        except OSError:
            pass

    # Reuse original MP3 directly for browser playback if already MP3 and duration aligns.
    if source_path.suffix.lower() == ".mp3" and abs(probed_duration - duration) <= 0.35:
        playback_file = source_path
    else:
        convert_to_playback_mp3(analysis_wav, playback_mp3)
        playback_file = playback_mp3
        try:
            mp3_duration = probe_audio(playback_mp3)
            if abs(mp3_duration - duration) > 0.35:
                playback_file = analysis_wav
            elif cached_playback_file is not None and playback_mp3.is_file():
                shutil.copy2(playback_mp3, cached_playback_file)
        except MediaValidationError:
            playback_file = analysis_wav

    return {
        "duration": duration,
        "analysis_wav": analysis_wav,
        "playback_file": playback_file,
        "peaks": peaks,
        "pcm_float32": pcm_float32,
        "source_hash": resolved_hash,
    }


def load_peaks(media_dir: Path) -> list[list[float]]:
    """Load saved single-channel peaks wrapped for WaveSurfer v7."""
    peaks_path = media_dir / "peaks.json"
    if not peaks_path.is_file():
        return []
    try:
        data = json.loads(peaks_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [data]
    except (OSError, json.JSONDecodeError):
        return []
    return []


def get_playback_file(media_dir: Path) -> tuple[Path, str] | None:
    """Return trusted playback file path and MIME type for an existing session."""
    mp3_path = media_dir / "playback.mp3"
    if mp3_path.is_file():
        return mp3_path, "audio/mpeg"
    source_mp3 = media_dir / "source.mp3"
    if source_mp3.is_file():
        return source_mp3, "audio/mpeg"
    wav_path = media_dir / "analysis.wav"
    if wav_path.is_file():
        return wav_path, "audio/wav"
    return None


def cleanup_intermediate_files(media_dir: Path) -> None:
    """Remove generated intermediate files while retaining source.* for retry."""
    for name in ("analysis.wav", "playback.mp3", "peaks.json"):
        target = media_dir / name
        if target.is_file():
            target.unlink(missing_ok=True)


def delete_media_dir(media_root: Path, transcript_id: str) -> None:
    """Safely delete a transcript's media directory."""
    target = resolve_media_dir(media_root, transcript_id)
    if target.exists() and target.is_dir():
        shutil.rmtree(target, ignore_errors=True)


def get_directory_size_bytes(directory: Path) -> int:
    """Calculate total size of stored files in bytes without following symlinks."""
    if not directory.is_dir():
        return 0
    total = 0
    for item in directory.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total
