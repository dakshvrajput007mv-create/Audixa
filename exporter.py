"""Deterministic export serializers for Audixa (TXT, SRT, VTT, MD, JSON, YouTube TXT)."""

from __future__ import annotations

import json
import re
from typing import Any

SUPPORTED_EXPORT_FORMATS = {"txt", "srt", "vtt", "md", "json", "youtube"}

EXPORT_META = {
    "txt": {"ext": "txt", "mimetype": "text/plain; charset=utf-8"},
    "srt": {"ext": "srt", "mimetype": "application/x-subrip; charset=utf-8"},
    "vtt": {"ext": "vtt", "mimetype": "text/vtt; charset=utf-8"},
    "md": {"ext": "md", "mimetype": "text/markdown; charset=utf-8"},
    "json": {"ext": "json", "mimetype": "application/json; charset=utf-8"},
    "youtube": {"ext": "txt", "mimetype": "text/plain; charset=utf-8"},
}

_MD_ESCAPE_RE = re.compile(r"([\\`*{}\[\]#<>|])")
_MD_LINE_PREFIX_RE = re.compile(r"^(\s*(?:\d+\.|[+\->]))(?=\s)", re.MULTILINE)


def timestamp(seconds: float, sep: str = ",") -> str:
    """Format seconds into HH:MM:SS,mmm (or HH:MM:SS.mmm)."""
    ms = max(0, round(float(seconds) * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02}{sep}{milli:03}"


def _ms_to_timestamp(ms: int, sep: str = ",") -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02}{sep}{milli:03}"


def format_short_timestamp(seconds: float) -> str:
    """Format seconds into MM:SS or HH:MM:SS when >= 1 hour."""
    total_sec = max(0, round(float(seconds)))
    h, rem = divmod(total_sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02}:{m:02}:{s:02}"
    return f"{m:02}:{s:02}"


def sanitize_filename_stem(name: str) -> str:
    """Sanitize an original filename into a safe download stem."""
    stem = re.sub(r"\.[^./\\]+$", "", name.strip())
    stem = re.sub(r"[^\w\-. ]+", "_", stem, flags=re.UNICODE).strip(" ._")
    return stem or "audixa-transcript"


def escape_markdown(text: str) -> str:
    """Escape Markdown syntax characters in user-supplied text without mangling prose punctuation."""
    escaped = _MD_ESCAPE_RE.sub(r"\\\1", text)
    escaped = _MD_LINE_PREFIX_RE.sub(r"\\\1", escaped)
    return escaped


def _prepare_subtitle_cues(segments: list[dict[str, Any]]) -> list[tuple[int, int, str]]:
    """Sort cues, round to ms, resolve overlaps, and guarantee positive cue duration."""
    ordered = sorted(segments, key=lambda s: (float(s["start"]), float(s["end"])))
    cues: list[tuple[int, int, str]] = []
    prev_end_ms = 0

    for seg in ordered:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        start_ms = max(0, round(float(seg["start"]) * 1000))
        end_ms = max(0, round(float(seg["end"]) * 1000))

        # Resolve invalid overlaps with prior cue without shifting playback DB data.
        if start_ms < prev_end_ms:
            start_ms = prev_end_ms
        if end_ms <= start_ms:
            end_ms = start_ms + 100

        cues.append((start_ms, end_ms, text))
        prev_end_ms = end_ms

    return cues


def export_txt(transcript: dict[str, Any], include_timestamps: bool = False) -> str:
    """Serialize plain transcript lines in chronological order."""
    ordered = sorted(transcript.get("segments", []), key=lambda s: float(s["start"]))
    lines: list[str] = []
    for seg in ordered:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        if include_timestamps:
            lines.append(f"[{format_short_timestamp(seg['start'])}] {text}")
        else:
            lines.append(text)
    return "\n".join(lines) + ("\n" if lines else "")


def export_srt(transcript: dict[str, Any]) -> str:
    """Serialize SubRip (.srt) cues with 1-based indexing and comma ms separator."""
    cues = _prepare_subtitle_cues(transcript.get("segments", []))
    blocks: list[str] = []
    for idx, (start_ms, end_ms, text) in enumerate(cues, start=1):
        start_str = _ms_to_timestamp(start_ms, sep=",")
        end_str = _ms_to_timestamp(end_ms, sep=",")
        blocks.append(f"{idx}\n{start_str} --> {end_str}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def export_vtt(transcript: dict[str, Any]) -> str:
    """Serialize WebVTT (.vtt) cues with WEBVTT header and dot ms separator."""
    cues = _prepare_subtitle_cues(transcript.get("segments", []))
    blocks: list[str] = ["WEBVTT"]
    for start_ms, end_ms, text in cues:
        start_str = _ms_to_timestamp(start_ms, sep=".")
        end_str = _ms_to_timestamp(end_ms, sep=".")
        blocks.append(f"{start_str} --> {end_str}\n{text}")
    return "\n\n".join(blocks) + "\n"


def export_md(transcript: dict[str, Any]) -> str:
    """Serialize Markdown document with escaped title, metadata, chapters, and transcript."""
    title = escape_markdown(str(transcript.get("original_name", "Untitled Audio")))
    duration = format_short_timestamp(float(transcript.get("duration", 0.0)))
    lang = escape_markdown(
        str(transcript.get("detected_language") or transcript.get("requested_language") or "unknown")
    )
    mode = escape_markdown(str(transcript.get("mode", "speech")))

    lines: list[str] = [
        f"# {title}",
        "",
        f"- **Duration:** {duration}",
        f"- **Language:** {lang}",
        f"- **Mode:** {mode}",
        "",
        "## Chapters",
        "",
    ]

    chapters = sorted(transcript.get("chapters", []), key=lambda c: float(c["start"]))
    if chapters:
        for ch in chapters:
            ts = format_short_timestamp(ch["start"])
            ch_title = escape_markdown(str(ch.get("title", "")).strip())
            lines.append(f"- `{ts}` {ch_title}")
    else:
        lines.append("- None")

    lines.extend(["", "## Transcript", ""])
    segments = sorted(transcript.get("segments", []), key=lambda s: float(s["start"]))
    for seg in segments:
        text = escape_markdown(str(seg.get("text", "")).strip())
        if not text:
            continue
        ts = format_short_timestamp(seg["start"])
        lines.append(f"**[{ts}]** {text}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def export_json(transcript: dict[str, Any]) -> str:
    """Serialize canonical JSON payload without private filesystem paths or internal errors."""
    payload = {
        "id": transcript["id"],
        "original_name": transcript["original_name"],
        "duration": round(float(transcript.get("duration", 0.0)), 3),
        "requested_language": transcript.get("requested_language"),
        "detected_language": transcript.get("detected_language"),
        "mode": transcript.get("mode"),
        "status": transcript.get("status"),
        "created_at": transcript.get("created_at"),
        "updated_at": transcript.get("updated_at"),
        "segments": [
            {
                "id": seg["id"],
                "start": round(float(seg["start"]), 3),
                "end": round(float(seg["end"]), 3),
                "text": seg["text"],
                "review": bool(seg.get("review", False)),
            }
            for seg in sorted(transcript.get("segments", []), key=lambda s: float(s["start"]))
        ],
        "chapters": [
            {
                "id": ch["id"],
                "title": ch["title"],
                "start": round(float(ch["start"]), 3),
                "end": round(float(ch["end"]), 3),
            }
            for ch in sorted(transcript.get("chapters", []), key=lambda c: float(c["start"]))
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def youtube_warnings(chapters: list[dict[str, Any]]) -> list[str]:
    """Return YouTube chapter guideline warnings without altering content."""
    warnings: list[str] = []
    if len(chapters) < 3:
        warnings.append("YouTube recommends at least 3 chapters.")
    if any((float(ch["end"]) - float(ch["start"])) < 10.0 for ch in chapters):
        warnings.append("One or more chapters are shorter than 10 seconds.")
    return warnings


def export_youtube(transcript: dict[str, Any]) -> tuple[str, list[str]]:
    """Serialize YouTube chapter list (00:00 Title) and return any guideline warnings."""
    chapters = sorted(transcript.get("chapters", []), key=lambda c: float(c["start"]))
    warnings = youtube_warnings(chapters)
    total_duration = float(transcript.get("duration", 0.0))
    use_hours = total_duration >= 3600.0

    lines: list[str] = []
    for ch in chapters:
        total_sec = max(0, round(float(ch["start"])))
        h, rem = divmod(total_sec, 3600)
        m, s = divmod(rem, 60)
        ts = f"{h:02}:{m:02}:{s:02}" if use_hours else f"{m:02}:{s:02}"
        title = " ".join(str(ch.get("title", "")).splitlines()).strip()
        lines.append(f"{ts} {title}")

    content = "\n".join(lines) + ("\n" if lines else "")
    return content, warnings


def serialize_export(
    transcript: dict[str, Any],
    fmt: str,
    include_timestamps: bool = False,
) -> tuple[bytes, str, str, list[str]]:
    """Serialize transcript into requested format, returning (bytes, filename, mimetype, warnings)."""
    fmt_key = fmt.lower().strip()
    if fmt_key not in SUPPORTED_EXPORT_FORMATS:
        raise ValueError(f"Unsupported export format: {fmt}")

    stem = sanitize_filename_stem(str(transcript.get("original_name", "audixa-transcript")))
    meta = EXPORT_META[fmt_key]
    suffix = "_chapters" if fmt_key == "youtube" else ""
    filename = f"{stem}{suffix}.{meta['ext']}"
    warnings: list[str] = []

    if fmt_key == "txt":
        text = export_txt(transcript, include_timestamps=include_timestamps)
    elif fmt_key == "srt":
        text = export_srt(transcript)
    elif fmt_key == "vtt":
        text = export_vtt(transcript)
    elif fmt_key == "md":
        text = export_md(transcript)
    elif fmt_key == "json":
        text = export_json(transcript)
    else:
        text, warnings = export_youtube(transcript)

    return text.encode("utf-8"), filename, meta["mimetype"], warnings
