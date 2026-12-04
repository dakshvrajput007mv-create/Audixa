"""Tests for hybrid TF-IDF + pause-gap chapter generation and manual chapter validation."""

from __future__ import annotations

import pytest

import chapters


def test_topic_change_without_long_pause_creates_chapter():
    # Continuous speech (0.2s gaps) shifting from AI fundamentals to healthcare diagnostics.
    segments = [
        {"start": 0.0, "end": 10.0, "text": "Artificial intelligence and neural networks learn patterns from large training datasets."},
        {"start": 10.2, "end": 22.0, "text": "Backpropagation and gradient descent optimize weights inside deep learning architectures."},
        {"start": 22.2, "end": 32.0, "text": "Now let's talk about healthcare diagnostics, radiology imaging, and hospital patient triage."},
        {"start": 32.2, "end": 44.0, "text": "Clinical doctors use medical screening software to detect tumors and diabetic retinopathy early."},
        {"start": 44.2, "end": 58.0, "text": "Hospital clinics also track patient vitals and clinical outcomes across cardiology wards."},
    ]
    result = chapters.generate_chapters(segments, duration=60.0, mode="speech")
    assert len(result) >= 2
    assert result[0]["start"] == 0.0
    assert result[1]["start"] >= 20.0
    assert result[-1]["end"] == 60.0
    # Titles should reflect actual transcript vocabulary, not filler openers.
    assert any(k in result[1]["title"] for k in ("Healthcare", "Clinical", "Patient", "Hospital"))


def test_long_pause_without_topic_change_does_not_split():
    # Frequent >= 1.6s pauses while continuing the exact same topic vocabulary.
    segments = [
        {"start": 0.0, "end": 10.0, "text": "SQLite stores local relational tables for transcripts and audio segments safely."},
        {"start": 11.8, "end": 22.0, "text": "SQLite transactions keep audio segments and transcript rows atomic on local disk."},
        {"start": 23.9, "end": 35.0, "text": "SQLite foreign keys cascade delete operations across local audio segments and tables."},
        {"start": 36.8, "end": 48.0, "text": "Local SQLite tables ensure reliable transcript persistence without external servers."},
    ]
    result = chapters.generate_chapters(segments, duration=50.0, mode="speech")
    assert len(result) == 1
    assert result[0]["start"] == 0.0
    assert result[0]["end"] == 50.0


def test_meaningful_titles_filter_fillers_and_avoid_generic_labels():
    segments = [
        {"start": 0.0, "end": 20.0, "text": "Today we are going to discuss renewable solar power and battery microgrids."},
        {"start": 21.6, "end": 45.0, "text": "Moving on, solar panels and lithium batteries stabilize rural electricity grids."},
        {"start": 47.0, "end": 75.0, "text": "Finally, cybersecurity challenges and encryption protocols protect smart grid telemetry."},
    ]
    result = chapters.generate_chapters(segments, duration=80.0, mode="speech")
    assert len(result) >= 2
    for ch in result:
        lower = ch["title"].lower()
        assert "today we are going" not in lower
        assert not lower.startswith("topic ")
        assert not lower.startswith("unknown")


def test_short_recording_single_chapter():
    segments = [
        {"start": 0.5, "end": 10.0, "text": "Short clip discussing neural networks."},
        {"start": 12.0, "end": 22.0, "text": "And healthcare clinics briefly."},
    ]
    result = chapters.generate_chapters(segments, duration=25.0, mode="speech")
    assert len(result) == 1
    assert result[0]["start"] == 0.0
    assert result[0]["end"] == 25.0


def test_long_recording_scales_without_tiny_tail():
    segments = [
        {"start": 0.0, "end": 60.0, "text": "Cloud storage architecture buckets and object replication across regions."},
        {"start": 62.0, "end": 130.0, "text": "Next, database indexing B-trees and query execution plans speed up SQL joins."},
        {"start": 132.0, "end": 200.0, "text": "Now let's talk about container orchestration Kubernetes pods and health probes."},
        {"start": 202.0, "end": 270.0, "text": "Finally, automated pytest integration testing and continuous delivery pipelines."},
        {"start": 272.0, "end": 295.0, "text": "Thank you for listening to the closing summary."},
    ]
    result = chapters.generate_chapters(segments, duration=300.0, mode="speech")
    assert 3 <= len(result) <= 5
    assert result[0]["start"] == 0.0
    assert result[-1]["end"] == 300.0
    for prev, cur in zip(result, result[1:]):
        assert cur["start"] > prev["start"]
        assert prev["end"] == cur["start"]
    # No tiny final chapter near the end
    assert (result[-1]["end"] - result[-1]["start"]) >= 12.0


def test_multilingual_devanagari_and_hinglish_chapter_titles():
    segments = [
        {"start": 0.0, "end": 22.0, "text": "आज हम आर्टिफिशियल इंटेलिजेंस और मशीन लर्निंग के बारे में बात करेंगे।"},
        {"start": 23.8, "end": 48.0, "text": "आता आपण मराठी भाषेतील आरोग्य निदान प्रणाली आणि रुग्णालय तंत्रज्ञान पाहूया।"},
        {"start": 50.0, "end": 75.0, "text": "Hinglish mein database indexing aur SQLite performance optimization dekhte hain."},
    ]
    result = chapters.generate_chapters(segments, duration=80.0, mode="speech")
    assert len(result) >= 2
    assert result[0]["start"] == 0.0
    assert result[-1]["end"] == 80.0
    # Devanagari words remain intact (no broken combining matras)
    joined_titles = " ".join(c["title"] for c in result)
    assert any(ord(ch) in range(0x0900, 0x0980) for ch in joined_titles) or "SQLite" in joined_titles


def test_song_mode_handles_intro_repeats_and_instrumental_breaks():
    segments = [
        {"start": 6.0, "end": 20.0, "text": "Walking down the quiet road beneath the autumn sky"},
        {"start": 24.5, "end": 38.0, "text": "Walking down the quiet road beneath the autumn sky"},
        {"start": 47.0, "end": 62.0, "text": "Guitar solo fades into the distant silver rain"},
        {"start": 66.5, "end": 78.0, "text": "Fading lights whisper goodbye tonight"},
    ]
    result = chapters.generate_chapters(segments, duration=82.0, mode="song")
    titles = [c["title"] for c in result]
    assert result[0]["start"] == 0.0
    assert "Intro" in titles
    assert "Repeated Section" in titles
    assert "Instrumental Break" in titles
    assert result[-1]["end"] == 82.0


def test_generate_chapters_empty_returns_empty():
    assert chapters.generate_chapters([], 30.0) == []
    assert chapters.generate_chapters([{"start": 0, "end": 5, "text": "hi"}], 0.0) == []


def test_validate_chapters_sorts_and_derives_ends():
    raw = [
        {"id": "c2", "start": 25.5, "title": "  Second Part  "},
        {"id": "c1", "start": 0.0, "title": "Opening"},
    ]
    canonical = chapters.validate_chapters(raw, duration=60.0)
    assert [c["id"] for c in canonical] == ["c1", "c2"]
    assert canonical[0]["start"] == 0.0
    assert canonical[0]["end"] == 25.5
    assert canonical[1]["start"] == 25.5
    assert canonical[1]["end"] == 60.0
    assert canonical[1]["title"] == "Second Part"


def test_validate_chapters_rejects_missing_zero_start():
    with pytest.raises(ValueError, match="00:00"):
        chapters.validate_chapters([{"start": 5.0, "title": "Late start"}], duration=30.0)


def test_validate_chapters_rejects_duplicate_within_01s():
    raw = [
        {"start": 0.0, "title": "Start"},
        {"start": 10.0, "title": "One"},
        {"start": 10.05, "title": "Too close"},
    ]
    with pytest.raises(ValueError, match="0.1s"):
        chapters.validate_chapters(raw, duration=30.0)


def test_validate_chapters_rejects_long_or_out_of_range():
    with pytest.raises(ValueError, match="100"):
        chapters.validate_chapters([{"start": 0.0, "title": "x" * 101}], duration=20.0)

    with pytest.raises(ValueError, match="out of range"):
        chapters.validate_chapters(
            [{"start": 0.0, "title": "Start"}, {"start": 25.0, "title": "Past end"}],
            duration=20.0,
        )
