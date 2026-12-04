"""Tests for all six deterministic export serializers and timestamp edge cases."""

from __future__ import annotations

import json

import exporter


SAMPLE_TRANSCRIPT = {
    "id": "11111111-1111-4111-8111-111111111111",
    "original_name": "Podcast [Episode #1] *Final*.mp3",
    "duration": 3665.5,
    "requested_language": "hi",
    "detected_language": "hi",
    "mode": "speech",
    "status": "completed",
    "created_at": "2026-12-04T10:00:00Z",
    "updated_at": "2026-12-04T10:05:00Z",
    "segments": [
        {"id": "s1", "start": 0.7, "end": 3.2, "text": "Welcome to our podcast.", "review": False},
        {"id": "s2", "start": 3.1, "end": 6.1, "text": "नमस्ते और मराठी चाचणी!", "review": False},
        {"id": "s3", "start": 3661.9999, "end": 3665.0, "text": "One hour mark reached.", "review": False},
    ],
    "chapters": [
        {"id": "c1", "start": 0.0, "end": 3.5, "title": "Introduction"},
        {"id": "c2", "start": 3.5, "end": 3665.5, "title": "Hindi & Marathi Test"},
    ],
}


def test_timestamp_millisecond_carry_and_hours():
    assert exporter.timestamp(0.7, ",") == "00:00:00,700"
    assert exporter.timestamp(3661.9999, ",") == "01:01:02,000"
    assert exporter.timestamp(3661.9999, ".") == "01:01:02.000"


def test_all_six_exports():
    txt_bytes, txt_name, txt_mime, _ = exporter.serialize_export(SAMPLE_TRANSCRIPT, "txt")
    txt_str = txt_bytes.decode("utf-8")
    assert txt_name.endswith(".txt")
    assert "text/plain" in txt_mime
    assert "नमस्ते और मराठी चाचणी!" in txt_str

    srt_bytes, srt_name, _, _ = exporter.serialize_export(SAMPLE_TRANSCRIPT, "srt")
    srt_str = srt_bytes.decode("utf-8")
    assert srt_name.endswith(".srt")
    assert "1\n00:00:00,700 --> 00:00:03,200\nWelcome to our podcast." in srt_str
    # Overlap between 3.200 and 3.100 resolved cleanly
    assert "2\n00:00:03,200 --> 00:00:06,100\nनमस्ते और मराठी चाचणी!" in srt_str
    assert "01:01:02,000 --> 01:01:05,000" in srt_str

    vtt_bytes, vtt_name, vtt_mime, _ = exporter.serialize_export(SAMPLE_TRANSCRIPT, "vtt")
    vtt_str = vtt_bytes.decode("utf-8")
    assert vtt_name.endswith(".vtt")
    assert "text/vtt" in vtt_mime
    assert vtt_str.startswith("WEBVTT\n\n")
    assert "00:00:00.700 --> 00:00:03.200" in vtt_str

    md_bytes, md_name, _, _ = exporter.serialize_export(SAMPLE_TRANSCRIPT, "md")
    md_str = md_bytes.decode("utf-8")
    assert md_name.endswith(".md")
    assert r"\*Final\*" in md_str
    assert "## Chapters" in md_str
    assert "## Transcript" in md_str

    json_bytes, json_name, _, _ = exporter.serialize_export(SAMPLE_TRANSCRIPT, "json")
    parsed = json.loads(json_bytes.decode("utf-8"))
    assert json_name.endswith(".json")
    assert parsed["id"] == SAMPLE_TRANSCRIPT["id"]
    assert len(parsed["segments"]) == 3
    assert "error" not in parsed
    assert "audio_url" not in parsed

    yt_bytes, yt_name, _, warnings = exporter.serialize_export(SAMPLE_TRANSCRIPT, "youtube")
    yt_str = yt_bytes.decode("utf-8")
    assert yt_name.endswith("_chapters.txt")
    assert yt_str.startswith("00:00:00 Introduction\n")
    assert len(warnings) == 2
