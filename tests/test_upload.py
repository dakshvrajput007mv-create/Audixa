"""Tests for upload validation, queue limits, and media safety."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

import app as audixa_app
import db


@pytest.fixture()
def client_env(tmp_path: Path):
    db_path = tmp_path / "test.db"
    media_dir = tmp_path / "media"
    application = audixa_app.create_app(
        {
            "TESTING": True,
            "DB_PATH": db_path,
            "MEDIA_DIR": media_dir,
            "MAX_FILE_BYTES": 2 * 1024 * 1024,
            "MAX_CONTENT_LENGTH": 3 * 1024 * 1024,
        }
    )
    # Prevent real inference in isolated upload validation tests unless needed.
    application.extensions["audixa_submit_job"] = lambda *args: None
    return application.test_client(), db_path, media_dir


def test_rejects_missing_file(client_env):
    client, _, _ = client_env
    resp = client.post("/upload", data={"language": "en", "mode": "speech"})
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "invalid_input"


def test_rejects_unsupported_extension(client_env):
    client, _, _ = client_env
    data = {"file": (io.BytesIO(b"hello"), "notes.txt"), "language": "en", "mode": "speech"}
    resp = client.post("/upload", data=data, content_type="multipart/form-data")
    assert resp.status_code == 415
    assert resp.get_json()["error"]["code"] == "unsupported_media"


def test_rejects_zero_byte_audio(client_env):
    client, _, media_dir = client_env
    data = {"file": (io.BytesIO(b""), "empty.mp3"), "language": "en", "mode": "speech"}
    resp = client.post("/upload", data=data, content_type="multipart/form-data")
    assert resp.status_code == 400
    assert list(media_dir.iterdir()) == []


def test_rejects_corrupt_mp3_bytes(client_env):
    client, _, media_dir = client_env
    data = {
        "file": (io.BytesIO(b"not really an mp3 audio stream"), "fake.MP3"),
        "language": "en",
        "mode": "speech",
    }
    resp = client.post("/upload", data=data, content_type="multipart/form-data")
    assert resp.status_code == 415
    assert list(media_dir.iterdir()) == []


def test_rejects_size_limit_with_413(client_env):
    client, _, media_dir = client_env
    oversized = b"\x00" * (2 * 1024 * 1024 + 100)
    data = {"file": (io.BytesIO(oversized), "big.wav"), "language": "en", "mode": "speech"}
    resp = client.post("/upload", data=data, content_type="multipart/form-data")
    assert resp.status_code == 413
    assert resp.get_json()["error"]["code"] == "payload_too_large"
    assert list(media_dir.iterdir()) == []


def test_rejects_video_without_audio_track(client_env, tmp_path: Path):
    client, _, media_dir = client_env
    video_only = tmp_path / "silent_video.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:d=1",
            "-c:v",
            "libx264",
            str(video_only),
        ],
        check=True,
        capture_output=True,
    )
    with video_only.open("rb") as fh:
        resp = client.post(
            "/upload",
            data={"file": (fh, "silent_video.mp4"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    assert resp.status_code == 415
    assert "audio" in resp.get_json()["error"]["message"].lower()
    assert list(media_dir.iterdir()) == []


def test_rejects_invalid_language_or_mode(client_env):
    client, _, _ = client_env
    resp = client.post(
        "/upload",
        data={"file": (io.BytesIO(b"abc"), "clip.wav"), "language": "xx", "mode": "speech"},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400
    resp2 = client.post(
        "/upload",
        data={"file": (io.BytesIO(b"abc"), "clip.wav"), "language": "en", "mode": "podcast_invalid"},
        content_type="multipart/form-data",
    )
    assert resp2.status_code == 400


def test_queue_cap_returns_409(client_env):
    client, db_path, _ = client_env
    for i in range(3):
        db.create_transcript(db_path, f"00000000-0000-4000-8000-00000000000{i}", f"a{i}.mp3", "en", "speech")

    sample_wav = Path("samples/demo_speech.wav")
    assert sample_wav.is_file()
    with sample_wav.open("rb") as fh:
        resp = client.post(
            "/upload",
            data={"file": (fh, "demo.wav"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "conflict"
