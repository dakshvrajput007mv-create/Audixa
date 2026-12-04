"""Tests for SQLite schema, cascade deletes, transactions, and startup recovery."""

from __future__ import annotations

from pathlib import Path

import pytest

import db


def test_complete_and_cascade_delete(tmp_path: Path):
    db_path = tmp_path / "audixa.db"
    db.init_db(db_path)

    tid = "11111111-1111-4111-8111-111111111111"
    db.create_transcript(db_path, tid, "sample.mp3", "hi", "speech")
    db.complete_transcript(
        db_path,
        transcript_id=tid,
        duration=45.5,
        detected_language="hi",
        segments=[
            {"id": "s1", "start": 0.5, "end": 4.2, "text": "नमस्ते दुनिया", "review": False},
            {"id": "s2", "start": 4.5, "end": 9.0, "text": "ऑडिक्सा में स्वागत है", "review": True},
        ],
        chapters=[
            {"id": "c1", "start": 0.0, "end": 45.5, "title": "Introduction"},
        ],
    )

    loaded = db.get_transcript(db_path, tid)
    assert loaded is not None
    assert loaded["status"] == "completed"
    assert loaded["progress"] == 100
    assert loaded["segments"][0]["text"] == "नमस्ते दुनिया"
    assert loaded["segments"][1]["review"] is True

    assert db.delete_transcript(db_path, tid) is True
    assert db.get_transcript(db_path, tid) is None

    with db.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM segments").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0] == 0


def test_update_segments_rejects_cross_transcript_id_and_rolls_back(tmp_path: Path):
    db_path = tmp_path / "audixa.db"
    db.init_db(db_path)

    tid1 = "11111111-1111-4111-8111-111111111111"
    tid2 = "22222222-2222-4222-8222-222222222222"
    db.create_transcript(db_path, tid1, "one.mp3", "en", "speech")
    db.create_transcript(db_path, tid2, "two.mp3", "en", "speech")

    db.complete_transcript(
        db_path,
        tid1,
        10.0,
        "en",
        [{"id": "seg-1", "start": 0.0, "end": 5.0, "text": "Original one", "review": False}],
        [{"id": "ch-1", "start": 0.0, "end": 10.0, "title": "Intro"}],
    )
    db.complete_transcript(
        db_path,
        tid2,
        10.0,
        "en",
        [{"id": "seg-2", "start": 0.0, "end": 5.0, "text": "Original two", "review": False}],
        [{"id": "ch-2", "start": 0.0, "end": 10.0, "title": "Intro"}],
    )

    with pytest.raises(ValueError, match="Unknown segment ID"):
        db.update_segments(
            db_path,
            tid1,
            [
                {"id": "seg-1", "text": "Should rollback"},
                {"id": "seg-2", "text": "Cross-ID attack"},
            ],
        )

    assert db.get_transcript(db_path, tid1)["segments"][0]["text"] == "Original one"
    assert db.get_transcript(db_path, tid2)["segments"][0]["text"] == "Original two"


def test_mark_interrupted_jobs_failed_on_startup(tmp_path: Path):
    db_path = tmp_path / "audixa.db"
    db.init_db(db_path)

    db.create_transcript(db_path, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "q.mp3", "en", "speech", status="queued")
    db.create_transcript(db_path, "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "p.mp3", "en", "speech", status="processing")
    db.create_transcript(db_path, "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "c.mp3", "en", "speech", status="completed")

    changed = db.mark_interrupted_jobs_failed(db_path)
    assert changed == 2
    assert db.get_transcript_meta(db_path, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")["status"] == "failed"
    assert db.get_transcript_meta(db_path, "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")["status"] == "failed"
    assert db.get_transcript_meta(db_path, "cccccccc-cccc-4ccc-8ccc-cccccccccccc")["status"] == "completed"
