"""End-to-end integration tests with real Faster-Whisper inference, HTTP 206 Range, cache, and cleanup."""

from __future__ import annotations

import time
import wave
from pathlib import Path

import pytest

import app as audixa_app


@pytest.fixture()
def live_client(tmp_path: Path):
    db_path = tmp_path / "live.db"
    media_dir = tmp_path / "media"
    cache_dir = tmp_path / "cache"
    application = audixa_app.create_app(
        {
            "TESTING": True,
            "DB_PATH": db_path,
            "MEDIA_DIR": media_dir,
            "CACHE_DIR": cache_dir,
        }
    )
    yield application.test_client(), db_path, media_dir, cache_dir
    application.extensions["audixa_executor"].shutdown(wait=True)


def _poll_until_terminal(client, job_id: str, timeout_s: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/status/{job_id}")
        assert resp.status_code == 200
        payload = resp.get_json()
        assert "elapsed_seconds" in payload
        if payload["status"] in ("completed", "failed", "no_speech"):
            return payload
        time.sleep(0.25)
    raise AssertionError("Job did not finish within timeout")


def test_real_mp3_end_to_end_pipeline(live_client):
    client, _, media_dir, _ = live_client
    sample_mp3 = Path("samples/demo_speech.mp3")
    assert sample_mp3.is_file()

    with sample_mp3.open("rb") as fh:
        up_resp = client.post(
            "/upload",
            data={"file": (fh, "demo_speech.mp3"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    assert up_resp.status_code == 202
    job_id = up_resp.get_json()["id"]

    final_status = _poll_until_terminal(client, job_id)
    assert final_status["status"] == "completed", final_status
    assert final_status["progress"] == 100
    assert final_status["editor_url"] == f"/editor/{job_id}"

    # Editor HTML loads
    ed_html = client.get(f"/editor/{job_id}")
    assert ed_html.status_code == 200

    # Transcript API payload
    tr_resp = client.get(f"/api/transcript/{job_id}")
    assert tr_resp.status_code == 200
    tr = tr_resp.get_json()
    assert len(tr["segments"]) >= 1
    assert len(tr["chapters"]) >= 1
    assert tr["chapters"][0]["start"] == 0.0
    assert len(tr["peaks"]) == 1 and len(tr["peaks"][0]) >= 2000

    # HTTP 206 Byte-Range audio serving (reusing original MP3 directly without re-encode)
    audio_resp = client.get(tr["audio_url"], headers={"Range": "bytes=0-1023"})
    assert audio_resp.status_code == 206
    assert "Content-Range" in audio_resp.headers
    assert len(audio_resp.data) == 1024
    audio_resp.close()

    # Edit Unicode transcript text & verify persistence
    seg_id = tr["segments"][0]["id"]
    put_seg = client.put(
        f"/api/transcript/{job_id}",
        json={"segments": [{"id": seg_id, "text": "Edited Audixa नमस्ते test."}]},
    )
    assert put_seg.status_code == 200
    assert put_seg.get_json()["segments"][0]["text"] == "Edited Audixa नमस्ते test."

    # Regenerate chapters uses latest saved transcript text
    regen_resp = client.post(f"/api/chapters/{job_id}/regenerate")
    assert regen_resp.status_code == 200
    assert regen_resp.get_json()["chapters"][0]["start"] == 0.0

    # Add manual chapter & verify sorted derived ends
    put_ch = client.put(
        f"/api/chapters/{job_id}",
        json={
            "chapters": [
                {"id": regen_resp.get_json()["chapters"][0]["id"], "start": 0.0, "title": "Opening"},
                {"start": 2.5, "title": "Second Marker"},
            ]
        },
    )
    assert put_ch.status_code == 200
    saved_chs = put_ch.get_json()["chapters"]
    assert len(saved_chs) == 2
    assert saved_chs[0]["end"] == 2.5

    # All six exports reflect latest persisted edits
    for fmt in ("txt", "srt", "vtt", "md", "json", "youtube"):
        exp = client.get(f"/api/export/{job_id}/{fmt}")
        assert exp.status_code == 200
        body = exp.data.decode("utf-8")
        if fmt == "youtube":
            assert "Second Marker" in body
        else:
            assert "Edited Audixa नमस्ते test." in body

    # Delete removes DB rows and UUID folder
    del_resp = client.delete(f"/api/transcript/{job_id}")
    assert del_resp.status_code == 204
    assert client.get(f"/api/transcript/{job_id}").status_code == 404
    assert not (media_dir / job_id).exists()


def test_safe_cache_reuse_never_overwrites_edits_and_respects_settings(live_client):
    client, _, _, cache_dir = live_client
    sample_mp3 = Path("samples/demo_speech.mp3")

    # Upload 1: creates cache entry and edits user text
    with sample_mp3.open("rb") as fh:
        r1 = client.post(
            "/upload",
            data={"file": (fh, "first.mp3"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    id1 = r1.get_json()["id"]
    assert _poll_until_terminal(client, id1)["status"] == "completed"
    tr1 = client.get(f"/api/transcript/{id1}").get_json()
    seg1_id = tr1["segments"][0]["id"]
    client.put(
        f"/api/transcript/{id1}",
        json={"segments": [{"id": seg1_id, "text": "User custom edited line."}]},
    )

    cache_files = list(cache_dir.glob("*.json"))
    assert len(cache_files) == 1

    # Upload 2: identical media + settings hits cache with independent ID and untouched edit on Upload 1
    with sample_mp3.open("rb") as fh:
        r2 = client.post(
            "/upload",
            data={"file": (fh, "second.mp3"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    id2 = r2.get_json()["id"]
    assert id2 != id1
    assert _poll_until_terminal(client, id2)["status"] == "completed"
    tr2 = client.get(f"/api/transcript/{id2}").get_json()
    assert tr2["segments"][0]["text"] != "User custom edited line."
    assert client.get(f"/api/transcript/{id1}").get_json()["segments"][0]["text"] == "User custom edited line."

    # Upload 3: different mode ('song') creates a distinct cache entry (does not reuse speech cache)
    with sample_mp3.open("rb") as fh:
        r3 = client.post(
            "/upload",
            data={"file": (fh, "song_mode.mp3"), "language": "en", "mode": "song"},
            content_type="multipart/form-data",
        )
    id3 = r3.get_json()["id"]
    assert _poll_until_terminal(client, id3)["status"] == "completed"
    assert len(list(cache_dir.glob("*.json"))) == 2


def test_real_mp4_video_audio_extraction(live_client):
    client, _, _, _ = live_client
    sample_mp4 = Path("samples/demo_speech.mp4")
    assert sample_mp4.is_file()

    with sample_mp4.open("rb") as fh:
        up_resp = client.post(
            "/upload",
            data={"file": (fh, "demo_speech.mp4"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    assert up_resp.status_code == 202
    job_id = up_resp.get_json()["id"]
    final_status = _poll_until_terminal(client, job_id)
    assert final_status["status"] == "completed", final_status


def test_exact_silence_yields_no_speech(live_client, tmp_path: Path):
    client, _, _, _ = live_client
    silent_wav = tmp_path / "silent.wav"
    with wave.open(str(silent_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 16000 * 2)

    with silent_wav.open("rb") as fh:
        up_resp = client.post(
            "/upload",
            data={"file": (fh, "silent.wav"), "language": "auto", "mode": "speech"},
            content_type="multipart/form-data",
        )
    assert up_resp.status_code == 202
    job_id = up_resp.get_json()["id"]
    final_status = _poll_until_terminal(client, job_id)
    assert final_status["status"] == "no_speech"
    assert client.get(f"/api/transcript/{job_id}").status_code == 409


def test_detect_hardware_profile_falls_back_to_cpu_when_cuda_unavailable(monkeypatch):
    import transcriber

    monkeypatch.setattr(transcriber.ctranslate2, "get_cuda_device_count", lambda: 0)
    profile = transcriber.detect_hardware_profile()
    assert profile["device"] == "cpu"
    assert profile["compute_type"] == "int8"
    assert 1 <= profile["cpu_threads"] <= 4

    def _raise_cuda():
        raise RuntimeError("CUDA driver version is insufficient")

    monkeypatch.setattr(transcriber.ctranslate2, "get_cuda_device_count", _raise_cuda)
    profile_err = transcriber.detect_hardware_profile()
    assert profile_err["device"] == "cpu"
    assert profile_err["compute_type"] == "int8"


def test_cache_hit_skips_whisper_and_ffmpeg_redecode(live_client, monkeypatch):
    import audio_processor
    import transcriber

    client, _, _, _ = live_client
    sample_mp3 = Path("samples/demo_speech.mp3")

    with sample_mp3.open("rb") as fh:
        r1 = client.post(
            "/upload",
            data={"file": (fh, "warm1.mp3"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    assert r1.status_code == 202
    id1 = r1.get_json()["id"]
    assert _poll_until_terminal(client, id1)["status"] == "completed"

    def _forbid(*_args, **_kwargs):
        raise AssertionError("Cache hit should bypass heavy FFmpeg/Whisper work")

    monkeypatch.setattr(audio_processor, "convert_to_analysis_wav", _forbid)
    monkeypatch.setattr(audio_processor, "convert_to_playback_mp3", _forbid)
    monkeypatch.setattr(transcriber, "get_model", _forbid)

    with sample_mp3.open("rb") as fh:
        r2 = client.post(
            "/upload",
            data={"file": (fh, "warm2.mp3"), "language": "en", "mode": "speech"},
            content_type="multipart/form-data",
        )
    assert r2.status_code == 202
    id2 = r2.get_json()["id"]
    assert id2 != id1
    st2 = _poll_until_terminal(client, id2)
    assert st2["status"] == "completed", st2
    tr2 = client.get(f"/api/transcript/{id2}").get_json()
    assert len(tr2["segments"]) >= 1
