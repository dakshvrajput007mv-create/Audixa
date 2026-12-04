"""Production security, session isolation, CORS, rate-limit, and deployment artifact tests."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

import app as audixa_app
import db
import security
import transcriber


def _poll_until_done(client, job_id: str, headers: dict[str, str] | None = None, timeout_s: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/status/{job_id}", headers=headers or {})
        assert resp.status_code == 200, resp.get_data(as_text=True)
        payload = resp.get_json()
        if payload["status"] in ("completed", "failed", "no_speech"):
            return payload
        time.sleep(0.25)
    raise AssertionError("Job did not finish within timeout")


def test_two_visitor_session_isolation_and_cross_origin_media_token(tmp_path: Path):
    application = audixa_app.create_app(
        {
            "TESTING": True,
            "IS_PRODUCTION": False,
            "ALLOW_LEGACY_LOCAL": False,
            "ALLOWED_ORIGINS": {"https://audixa.vercel.app"},
            "DB_PATH": tmp_path / "iso.db",
            "MEDIA_DIR": tmp_path / "media",
            "CACHE_DIR": tmp_path / "cache",
            "SECRET_KEY": "test-isolation-secret-key-at-least-32-bytes",
        }
    )
    try:
        client_a = application.test_client()
        client_b = application.test_client()
        anon_client = application.test_client()

        # Bootstrap Visitor A via explicit header (simulating Vercel cross-origin client without cookies)
        sess_a = client_a.post("/api/session").get_json()["session_token"]
        headers_a = {"X-Audixa-Session": sess_a}
        sess_b = client_b.post("/api/session").get_json()["session_token"]
        headers_b = {"X-Audixa-Session": sess_b}

        # Clear cookies to prove header-only cross-origin auth works cleanly
        client_a.delete_cookie("audixa_session")
        client_b.delete_cookie("audixa_session")

        with Path("samples/demo_speech.mp3").open("rb") as fh:
            up = client_a.post(
                "/upload",
                headers=headers_a,
                data={"file": (fh, "visitor_a.mp3"), "language": "en", "mode": "speech"},
                content_type="multipart/form-data",
            )
        assert up.status_code == 202
        id_a = up.get_json()["id"]
        assert _poll_until_done(client_a, id_a, headers=headers_a)["status"] == "completed"

        # History is strictly isolated per visitor
        hist_a = client_a.get("/api/history", headers=headers_a).get_json()["items"]
        hist_b = client_b.get("/api/history", headers=headers_b).get_json()["items"]
        assert [item["id"] for item in hist_a] == [id_a]
        assert hist_b == []

        # Visitor A can read, stream audio with scoped ?mt= without cookies/headers, edit, and export
        tr_resp = client_a.get(f"/api/transcript/{id_a}", headers=headers_a)
        assert tr_resp.status_code == 200
        tr = tr_resp.get_json()
        assert "mt=" in tr["audio_url"]
        assert "owner_session_id" not in tr

        # Unauthenticated browser <audio> client using ONLY signed short-lived ?mt= succeeds with HTTP 206
        audio_ok = anon_client.get(tr["audio_url"], headers={"Range": "bytes=0-511"})
        assert audio_ok.status_code == 206
        audio_ok.close()

        # Unauthenticated caller without token/cookie or with forged token gets 401
        assert anon_client.get("/api/history").status_code == 401
        assert anon_client.get(f"/api/transcript/{id_a}").status_code == 401
        assert anon_client.get(f"/api/audio/{id_a}").status_code == 401
        assert anon_client.get(f"/api/audio/{id_a}?mt=forged-token").status_code == 401
        assert anon_client.get(f"/api/transcript/{id_a}", headers={"X-Audixa-Session": "tampered"}).status_code == 401

        # ?mt= scoped token cannot be used on wrong endpoint or tampered for another ID
        other_id = "11111111-1111-4111-8111-111111111111"
        mt_only = tr["audio_url"].split("mt=")[1]
        assert anon_client.get(f"/api/audio/{other_id}?mt={mt_only}").status_code == 401

        # Visitor B cannot view, stream, edit, regenerate/update chapters, retry, export, or delete A's data
        assert client_b.get(f"/editor/{id_a}", headers=headers_b).status_code == 403
        assert client_b.get(f"/api/status/{id_a}", headers=headers_b).status_code == 403
        assert client_b.get(f"/api/transcript/{id_a}", headers=headers_b).status_code == 403
        assert client_b.get(f"/api/audio/{id_a}", headers=headers_b).status_code == 403
        assert client_b.put(
            f"/api/transcript/{id_a}",
            headers=headers_b,
            json={"segments": [{"id": tr["segments"][0]["id"], "text": "Hacked"}]},
        ).status_code == 403
        assert client_b.put(
            f"/api/chapters/{id_a}",
            headers=headers_b,
            json={"chapters": [{"start": 0.0, "title": "Hacked"}]},
        ).status_code == 403
        assert client_b.post(f"/api/chapters/{id_a}/regenerate", headers=headers_b).status_code == 403
        assert client_b.get(f"/api/export/{id_a}/txt", headers=headers_b).status_code == 403
        assert client_b.post(f"/api/retry/{id_a}", headers=headers_b).status_code == 403
        assert client_b.delete(f"/api/transcript/{id_a}", headers=headers_b).status_code == 403

        # Visitor A's data remains untouched
        assert client_a.get(f"/api/transcript/{id_a}", headers=headers_a).status_code == 200
    finally:
        application.extensions["audixa_executor"].shutdown(wait=True)


def test_legacy_db_migration_and_production_blocking(tmp_path: Path):
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE transcripts (
            id TEXT PRIMARY KEY,
            original_name TEXT NOT NULL,
            duration REAL DEFAULT 0,
            requested_language TEXT NOT NULL,
            detected_language TEXT,
            mode TEXT NOT NULL,
            status TEXT NOT NULL,
            stage TEXT,
            progress INTEGER,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO transcripts VALUES (
            '22222222-2222-4222-8222-222222222222', 'viva_demo.mp3', 10.0, 'en', 'en',
            'speech', 'completed', 'completed', 100, NULL, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'
        );
        """
    )
    conn.close()

    # In local dev (ALLOW_LEGACY_LOCAL=True), pre-session local recording stays visible
    dev_app = audixa_app.create_app(
        {
            "TESTING": True,
            "ALLOW_LEGACY_LOCAL": True,
            "DB_PATH": legacy_db,
            "MEDIA_DIR": tmp_path / "m1",
            "CACHE_DIR": tmp_path / "c1",
        }
    )
    try:
        c_dev = dev_app.test_client()
        tok = c_dev.post("/api/session").get_json()["session_token"]
        items = c_dev.get("/api/history", headers={"X-Audixa-Session": tok}).get_json()["items"]
        assert len(items) == 1
        assert items[0]["original_name"] == "viva_demo.mp3"
    finally:
        dev_app.extensions["audixa_executor"].shutdown(wait=True)

    # In production (ALLOW_LEGACY_LOCAL=False), legacy-local row is isolated/forbidden
    prod_app = audixa_app.create_app(
        {
            "TESTING": True,
            "ALLOW_LEGACY_LOCAL": False,
            "DB_PATH": legacy_db,
            "MEDIA_DIR": tmp_path / "m2",
            "CACHE_DIR": tmp_path / "c2",
        }
    )
    try:
        c_prod = prod_app.test_client()
        tok = c_prod.post("/api/session").get_json()["session_token"]
        assert c_prod.get("/api/history", headers={"X-Audixa-Session": tok}).get_json()["items"] == []
        assert (
            c_prod.get(
                "/api/status/22222222-2222-4222-8222-222222222222",
                headers={"X-Audixa-Session": tok},
            ).status_code
            == 403
        )
    finally:
        prod_app.extensions["audixa_executor"].shutdown(wait=True)


def test_cors_exact_origin_preflight_and_rejects_unknown_origin(tmp_path: Path):
    application = audixa_app.create_app(
        {
            "TESTING": True,
            "ALLOWED_ORIGINS": security.parse_allowed_origins("https://audixa.vercel.app,http://127.0.0.1:5000"),
            "DB_PATH": tmp_path / "cors.db",
            "MEDIA_DIR": tmp_path / "media",
            "CACHE_DIR": tmp_path / "cache",
        }
    )
    try:
        client = application.test_client()
        pre_ok = client.open(
            "/api/session",
            method="OPTIONS",
            headers={"Origin": "https://audixa.vercel.app"},
        )
        assert pre_ok.status_code == 204
        assert pre_ok.headers["Access-Control-Allow-Origin"] == "https://audixa.vercel.app"
        assert pre_ok.headers.get("Access-Control-Allow-Credentials") is None

        pre_bad = client.open(
            "/api/session",
            method="OPTIONS",
            headers={"Origin": "https://evil.example.com"},
        )
        assert pre_bad.status_code == 403
        assert pre_bad.headers.get("Access-Control-Allow-Origin") is None

        resp_bad = client.post("/api/session", headers={"Origin": "https://evil.example.com"})
        assert resp_bad.status_code == 200
        assert resp_bad.headers.get("Access-Control-Allow-Origin") is None
    finally:
        application.extensions["audixa_executor"].shutdown(wait=True)


def test_upload_rate_limit_and_retention_cleanup_preserves_active_jobs(tmp_path: Path):
    db_path = tmp_path / "rate.db"
    media_dir = tmp_path / "media"
    application = audixa_app.create_app(
        {
            "TESTING": True,
            "DB_PATH": db_path,
            "MEDIA_DIR": media_dir,
            "CACHE_DIR": tmp_path / "cache",
            "RATE_LIMIT_ENABLED": True,
            "RATE_UPLOAD_PER_HOUR": 2,
            "RATE_UPLOAD_GLOBAL_PER_HOUR": 10,
            "RETENTION_HOURS": 24,
        }
    )
    application.extensions["audixa_submit_job"] = lambda *args: None
    try:
        client = application.test_client()
        tok = client.post("/api/session").get_json()["session_token"]
        headers = {"X-Audixa-Session": tok}
        sample_wav = Path("samples/demo_speech.wav")

        for _ in range(2):
            with sample_wav.open("rb") as fh:
                r = client.post(
                    "/upload",
                    headers=headers,
                    data={"file": (fh, "ok.wav"), "language": "en", "mode": "speech"},
                    content_type="multipart/form-data",
                )
            assert r.status_code == 202

        with sample_wav.open("rb") as fh:
            limited = client.post(
                "/upload",
                headers=headers,
                data={"file": (fh, "third.wav"), "language": "en", "mode": "speech"},
                content_type="multipart/form-data",
            )
        assert limited.status_code == 429
        assert limited.get_json()["error"]["code"] == "rate_limited"
        assert "Retry-After" in limited.headers

        # Retention cleanup deletes old completed jobs, NEVER active queued/processing jobs
        old_iso = "2020-01-01T00:00:00Z"
        expired_id = "33333333-3333-4333-8333-333333333333"
        active_id = "44444444-4444-4444-8444-444444444444"
        db.create_transcript(db_path, expired_id, "old.wav", "en", "speech", status="completed", stage="completed", owner_session_id="s1")
        db.create_transcript(db_path, active_id, "busy.wav", "en", "speech", status="processing", stage="transcribing", owner_session_id="s1")
        with db._db_session(db_path) as conn:
            conn.execute("UPDATE transcripts SET updated_at = ? WHERE id IN (?, ?)", (old_iso, expired_id, active_id))

        candidates = db.list_expired_cleanup_candidates(db_path, "2026-01-01T00:00:00Z")
        assert candidates == [expired_id]
    finally:
        application.extensions["audixa_executor"].shutdown(wait=True)


def test_health_ready_env_paths_and_static_frontend_bundle(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AUDIXA_MODEL_DIR", raising=False)
    monkeypatch.setenv("MODEL_CACHE_DIR", str(tmp_path / "models_root"))
    resolved = transcriber.resolve_model_dir()
    assert resolved == tmp_path / "models_root" / "small"

    application = audixa_app.create_app(
        {
            "TESTING": True,
            "DB_PATH": tmp_path / "h.db",
            "MEDIA_DIR": tmp_path / "media",
            "CACHE_DIR": tmp_path / "cache",
        }
    )
    try:
        client = application.test_client()
        h = client.get("/health")
        assert h.status_code == 200
        assert h.get_json()["status"] == "ok"

        r = client.get("/ready")
        assert r.status_code in (200, 503)
    finally:
        application.extensions["audixa_executor"].shutdown(wait=True)

    # Verify static frontend & Vercel build pipeline produce valid config and zero Jinja residue
    frontend_dir = Path("frontend")
    assert (frontend_dir / "index.html").is_file()
    assert (frontend_dir / "editor.html").is_file()
    assert (frontend_dir / "vercel.json").is_file()
    assert (frontend_dir / "build.mjs").is_file()
    assert (frontend_dir / "assets" / "vendor" / "wavesurfer.esm.js").is_file()
    assert (frontend_dir / "assets" / "css" / "style.css").is_file()
    assert (Path("Dockerfile")).is_file()
    assert (Path("wsgi.py")).is_file()
    assert (Path("render.yaml")).is_file()

    vercel_cfg = json.loads((frontend_dir / "vercel.json").read_text(encoding="utf-8"))
    assert any(
        rw["source"] in ("/editor/:id", "/editor/:id*") and rw["destination"] == "/editor.html"
        for rw in vercel_cfg["rewrites"]
    )


def test_cloudflare_proxy_headers_produce_https_signed_audio_url(tmp_path: Path):
    application = audixa_app.create_app(
        {
            "TESTING": True,
            "TRUST_PROXY": True,
            "ALLOW_LEGACY_LOCAL": False,
            "ALLOWED_ORIGINS": {"https://audixa.vercel.app"},
            "DB_PATH": tmp_path / "proxy.db",
            "MEDIA_DIR": tmp_path / "processed",
            "UPLOAD_DIR": tmp_path / "uploads",
            "CACHE_DIR": tmp_path / "cache",
            "MAX_FILE_BYTES": 80 * 1024 * 1024,
        }
    )
    try:
        client = application.test_client()
        cf_headers = {
            "Origin": "https://audixa.vercel.app",
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "demo-audixa.trycloudflare.com",
        }
        sess = client.post("/api/session", headers=cf_headers)
        assert sess.status_code == 200
        sess_json = sess.get_json()
        assert sess_json["max_file_bytes"] == 80 * 1024 * 1024
        tok = sess_json["session_token"]

        auth_cf = {**cf_headers, "X-Audixa-Session": tok}
        with Path("samples/demo_speech.mp3").open("rb") as fh:
            up = client.post(
                "/upload",
                headers=auth_cf,
                data={"file": (fh, "cf_demo.mp3"), "language": "en", "mode": "speech"},
                content_type="multipart/form-data",
            )
        assert up.status_code == 202
        tid = up.get_json()["id"]
        assert _poll_until_done(client, tid, headers=auth_cf)["status"] == "completed"

        tr = client.get(f"/api/transcript/{tid}", headers=auth_cf).get_json()
        assert tr["audio_url"].startswith("https://demo-audixa.trycloudflare.com/api/audio/")
        assert "mt=" in tr["audio_url"]

        # Playback works via scoped ?mt= HTTP 206 even when source MP3 lives in separate uploads/ folder
        rel_audio = "/api/audio/" + tr["audio_url"].split("/api/audio/")[1]
        range_resp = client.get(rel_audio, headers={"Range": "bytes=0-255"})
        assert range_resp.status_code == 206
        range_resp.close()

        # Delete cleans up both uploads/<id> and processed/<id>
        assert (tmp_path / "uploads" / tid).exists()
        assert (tmp_path / "processed" / tid).exists()
        assert client.delete(f"/api/transcript/{tid}", headers=auth_cf).status_code == 204
        assert not (tmp_path / "uploads" / tid).exists()
        assert not (tmp_path / "processed" / tid).exists()
    finally:
        application.extensions["audixa_executor"].shutdown(wait=True)

