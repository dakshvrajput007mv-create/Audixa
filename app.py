"""Flask web application, REST API, security isolation, and worker queue for Audixa."""

from __future__ import annotations

import io
import logging
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, make_response, redirect, render_template, request, send_file, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

import audio_processor
import chapters
import db
import exporter
import security
import transcriber

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("audixa")

PROJECT_ROOT = Path(__file__).resolve().parent
MAX_QUEUE_JOBS = 3
MAX_SEGMENT_TEXT_LENGTH = 10000
SESSION_COOKIE_NAME = "audixa_session"


def _api_error(status_code: int, code: str, message: str):
    response = jsonify({"error": {"code": code, "message": message}})
    response.status_code = status_code
    return response


def _elapsed_from_iso(created_at: str) -> float:
    try:
        dt = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _iso_hours_ago(hours: float) -> str:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    return cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_meta_for_client(meta: dict[str, Any]) -> dict[str, Any]:
    """Strip internal fields like owner_session_id before sending metadata to browser clients."""
    return {
        "id": meta["id"],
        "original_name": meta["original_name"],
        "duration": meta["duration"],
        "requested_language": meta["requested_language"],
        "detected_language": meta["detected_language"],
        "mode": meta["mode"],
        "status": meta["status"],
        "stage": meta["stage"],
        "progress": meta["progress"],
        "error": meta["error"],
        "created_at": meta["created_at"],
        "updated_at": meta["updated_at"],
    }


def create_app(config_overrides: dict[str, Any] | None = None) -> Flask:
    """Create and configure the Audixa Flask application."""
    app = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT / "templates"),
        static_folder=str(PROJECT_ROOT / "static"),
    )

    overrides = config_overrides or {}
    testing = bool(overrides.get("TESTING", False))
    audixa_env = os.environ.get("AUDIXA_ENV", "development").strip().lower()
    is_prod = audixa_env == "production" and not testing

    data_dir = Path(os.environ.get("AUDIXA_DATA_DIR", PROJECT_ROOT / "data"))
    db_path = Path(
        os.environ.get("DATABASE_PATH")
        or os.environ.get("AUDIXA_DB_PATH")
        or (data_dir / "audixa.db")
    )
    media_dir = Path(os.environ.get("AUDIXA_MEDIA_DIR", data_dir / "media"))
    upload_dir = Path(os.environ.get("AUDIXA_UPLOAD_DIR", media_dir))
    cache_dir = Path(os.environ.get("AUDIXA_CACHE_DIR", data_dir / "cache"))
    model_dir = transcriber.resolve_model_dir()
    max_file_bytes = int(os.environ.get("AUDIXA_MAX_FILE_BYTES", audio_processor.MAX_FILE_BYTES))
    max_storage_bytes = int(os.environ.get("AUDIXA_MAX_STORAGE_BYTES", str(3_500_000_000)))
    retention_hours = float(os.environ.get("AUDIXA_RETENTION_HOURS", "24" if is_prod else "0"))
    auto_download_model = os.environ.get("AUDIXA_AUTO_DOWNLOAD_MODEL", "1" if is_prod else "0") in ("1", "true", "yes")
    allow_legacy_raw = os.environ.get("AUDIXA_ALLOW_LEGACY_LOCAL", "0" if is_prod else "1")
    allow_legacy_local = allow_legacy_raw in ("1", "true", "yes")
    trust_proxy = is_prod or (os.environ.get("AUDIXA_TRUST_PROXY", "0") in ("1", "true", "yes"))
    public_base_url = os.environ.get("AUDIXA_PUBLIC_BASE_URL", "").strip().rstrip("/")

    allowed_origins = security.parse_allowed_origins(os.environ.get("AUDIXA_ALLOWED_ORIGINS"))
    secret_key = security.resolve_secret_key(
        data_dir,
        testing=testing,
        configured_key=overrides.get("SECRET_KEY"),
    )

    app.config.update(
        AUDIXA_ENV=audixa_env,
        IS_PRODUCTION=is_prod,
        TRUST_PROXY=trust_proxy,
        PUBLIC_BASE_URL=public_base_url,
        DATA_DIR=data_dir,
        DB_PATH=db_path,
        MEDIA_DIR=media_dir,
        UPLOAD_DIR=upload_dir,
        CACHE_DIR=cache_dir,
        MODEL_DIR=model_dir,
        SECRET_KEY=secret_key,
        MAX_FILE_BYTES=max_file_bytes,
        MAX_CONTENT_LENGTH=max_file_bytes + 2 * 1024 * 1024,
        MAX_STORAGE_BYTES=max_storage_bytes,
        RETENTION_HOURS=retention_hours,
        AUTO_DOWNLOAD_MODEL=auto_download_model,
        ALLOW_LEGACY_LOCAL=allow_legacy_local,
        ALLOWED_ORIGINS=allowed_origins,
        RATE_LIMIT_ENABLED=not testing,
        RATE_UPLOAD_PER_HOUR=int(os.environ.get("AUDIXA_RATE_UPLOAD_PER_HOUR", "15")),
        RATE_UPLOAD_GLOBAL_PER_HOUR=int(os.environ.get("AUDIXA_RATE_UPLOAD_GLOBAL_PER_HOUR", "60")),
        RATE_API_PER_MIN=int(os.environ.get("AUDIXA_RATE_API_PER_MIN", "240")),
        MEDIA_TOKEN_TTL_SECONDS=int(os.environ.get("AUDIXA_MEDIA_TOKEN_TTL_SECONDS", "900")),
        ENABLE_CACHE=True,
        JSON_AS_ASCII=False,
    )
    if overrides:
        app.config.update(overrides)

    app.json.ensure_ascii = False
    if bool(app.config.get("TRUST_PROXY", False)):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]

    resolved_db: Path = Path(app.config["DB_PATH"])
    resolved_media: Path = Path(app.config["MEDIA_DIR"])
    resolved_upload: Path = Path(overrides.get("UPLOAD_DIR", app.config["MEDIA_DIR"] if "MEDIA_DIR" in overrides else app.config["UPLOAD_DIR"]))
    resolved_cache: Path = Path(app.config["CACHE_DIR"])
    resolved_model: Path = Path(app.config["MODEL_DIR"])
    resolved_secret: str = str(app.config["SECRET_KEY"])

    resolved_media.mkdir(parents=True, exist_ok=True)
    resolved_upload.mkdir(parents=True, exist_ok=True)
    resolved_cache.mkdir(parents=True, exist_ok=True)
    db.init_db(resolved_db)
    interrupted = db.mark_interrupted_jobs_failed(resolved_db)
    if interrupted:
        logger.warning("Marked %d interrupted job(s) as failed on startup.", interrupted)

    rate_limiter = security.SlidingWindowLimiter()
    app.extensions["audixa_rate_limiter"] = rate_limiter

    def cleanup_expired_recordings() -> int:
        """Delete expired non-active recordings when retention policy is enabled."""
        hours = float(app.config.get("RETENTION_HOURS", 0) or 0)
        if hours <= 0:
            return 0
        cutoff_iso = _iso_hours_ago(hours)
        candidate_ids = db.list_expired_cleanup_candidates(resolved_db, cutoff_iso)
        removed = 0
        for tid in candidate_ids:
            meta = db.get_transcript_meta(resolved_db, tid)
            if meta is None or meta["status"] in ("queued", "processing"):
                continue
            db.delete_transcript(resolved_db, tid)
            audio_processor.delete_media_dir(resolved_media, tid)
            if resolved_upload != resolved_media:
                audio_processor.delete_media_dir(resolved_upload, tid)
            removed += 1
        if removed:
            logger.info("Cleaned up %d expired recording(s) older than %.1fh.", removed, hours)
        return removed

    cleanup_expired_recordings()

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audixa-worker")
    app.extensions["audixa_executor"] = executor
    transcribe_started_monotonic: dict[str, float] = {}

    def _client_ip() -> str:
        return (request.remote_addr or "local").strip()

    def _resolve_session() -> tuple[str | None, bool]:
        """Resolve signed session ID from header (preferred) or cookie; flag invalid explicit tokens."""
        header_tok = request.headers.get("X-Audixa-Session", "").strip()
        if header_tok:
            sid = security.verify_session_token(resolved_secret, header_tok)
            return sid, sid is None
        cookie_tok = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
        if cookie_tok:
            sid = security.verify_session_token(resolved_secret, cookie_tok)
            return sid, False
        return None, False

    def _set_session_cookie(response, session_id: str) -> None:
        token = security.sign_session_token(resolved_secret, session_id)
        response.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            httponly=True,
            samesite="Lax",
            secure=bool(app.config.get("IS_PRODUCTION", False)),
            max_age=30 * 86400,
        )

    def _is_owner(meta: dict[str, Any], session_id: str) -> bool:
        if meta["owner_session_id"] == session_id:
            return True
        if bool(app.config.get("ALLOW_LEGACY_LOCAL", False)) and meta["owner_session_id"] == "legacy-local":
            return True
        return False

    def _check_rate(bucket: str, key: str, limit: int, window_seconds: float):
        if not bool(app.config.get("RATE_LIMIT_ENABLED", True)):
            return None
        ok, retry_after = rate_limiter.check(f"{bucket}:{key}", limit, window_seconds)
        if ok:
            return None
        resp = _api_error(
            429,
            "rate_limited",
            f"Too many requests. Please wait {retry_after} seconds and try again.",
        )
        resp.headers["Retry-After"] = str(retry_after)
        return resp

    def _authorize_transcript(transcript_id: str, need_full: bool = False):
        if not audio_processor.is_valid_uuid(transcript_id):
            return None, None, _api_error(404, "not_found", "Recording not found.")
        sid, invalid_header = _resolve_session()
        if sid is None or invalid_header:
            return None, None, _api_error(401, "unauthorized", "Valid session required.")
        record = db.get_transcript(resolved_db, transcript_id) if need_full else db.get_transcript_meta(resolved_db, transcript_id)
        if record is None:
            return None, None, _api_error(404, "not_found", "Recording not found.")
        if not _is_owner(record, sid):
            return None, None, _api_error(403, "forbidden", "You do not have permission to access this recording.")
        return sid, record, None

    @app.before_request
    def handle_cors_preflight_and_rate_limit():
        if request.method == "OPTIONS":
            origin = (request.headers.get("Origin") or "").rstrip("/")
            if origin and origin in app.config["ALLOWED_ORIGINS"]:
                resp = make_response("", 204)
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Vary"] = "Origin"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Audixa-Session, Range"
                resp.headers["Access-Control-Max-Age"] = "600"
                return resp
            return make_response("", 403)

        if request.path in ("/health", "/ready") or request.path.startswith("/static/"):
            return None

        if request.path.startswith("/api/") or request.path == "/upload":
            sid, _ = _resolve_session()
            rate_key = sid or _client_ip()
            limited = _check_rate("api", rate_key, int(app.config["RATE_API_PER_MIN"]), 60.0)
            if limited is not None:
                return limited
        return None

    @app.after_request
    def apply_cors_and_security_headers(response):
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if origin and origin in app.config["ALLOWED_ORIGINS"]:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Audixa-Session, Range"
            response.headers["Access-Control-Expose-Headers"] = (
                "Content-Disposition, Content-Range, Accept-Ranges, Content-Length, X-Audixa-Warning"
            )

        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.path.startswith("/api/") and not request.path.startswith("/api/audio/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    def run_transcription_job(
        transcript_id: str,
        requested_language: str,
        mode: str,
        use_cache: bool = True,
    ) -> None:
        """Background worker function receiving only immutable values."""
        job_media_dir = audio_processor.resolve_media_dir(resolved_media, transcript_id)
        job_upload_dir = audio_processor.resolve_media_dir(resolved_upload, transcript_id)
        source_path = audio_processor.find_source_file(job_upload_dir) or audio_processor.find_source_file(job_media_dir)
        if source_path is None:
            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="failed",
                stage="failed",
                error="Uploaded source audio file could not be located.",
            )
            return

        auto_dl = bool(app.config.get("AUTO_DOWNLOAD_MODEL", False))
        try:
            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="processing",
                stage="preparing",
            )
            effective_cache = use_cache and bool(app.config.get("ENABLE_CACHE", True))
            source_hash = audio_processor.compute_source_sha256(source_path)
            cache_hit = effective_cache and transcriber.has_cached_transcript(
                resolved_cache,
                source_hash,
                requested_language=requested_language,
                mode=mode,
            )
            media_info = audio_processor.prepare_audio(
                source_path,
                job_media_dir,
                cache_dir=resolved_cache if effective_cache else None,
                source_hash=source_hash,
                skip_analysis_on_cache_hit=cache_hit,
            )
            duration = float(media_info["duration"])
            analysis_wav = Path(media_info["analysis_wav"])

            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="processing",
                stage="loading_model",
                duration=duration,
            )
            if not cache_hit:
                transcriber.get_model(resolved_model, auto_download=auto_dl)

            transcribe_started_monotonic[transcript_id] = time.monotonic()
            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="processing",
                stage="transcribing",
                progress=0,
            )

            last_publish_time = time.monotonic()
            last_pct = 0

            def on_progress(end_sec: float) -> None:
                nonlocal last_publish_time, last_pct
                if duration <= 0:
                    return
                pct = min(95, max(last_pct, int((end_sec / duration) * 95)))
                now_mono = time.monotonic()
                if pct > last_pct and (now_mono - last_publish_time >= 1.0 or pct >= 90):
                    last_pct = pct
                    last_publish_time = now_mono
                    db.update_transcript_status(
                        resolved_db,
                        transcript_id,
                        status="processing",
                        stage="transcribing",
                        progress=pct,
                    )

            segments, detected_language = transcriber.transcribe_audio(
                analysis_wav,
                requested_language=requested_language,
                mode=mode,
                duration=duration,
                model_dir=resolved_model,
                on_segment_progress=on_progress,
                cache_dir=resolved_cache if effective_cache else None,
                use_cache=effective_cache,
                pcm_audio=media_info.get("pcm_float32"),
                content_hash=media_info.get("source_hash"),
            )

            if not segments:
                db.update_transcript_status(
                    resolved_db,
                    transcript_id,
                    status="no_speech",
                    stage="no_speech",
                    progress=None,
                    detected_language=detected_language,
                    error="No recognizable speech was found. Try a different language or audio type.",
                )
                return

            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="processing",
                stage="chapters",
                progress=96,
                detected_language=detected_language,
            )
            generated_chapters = chapters.generate_chapters(segments, duration, mode=mode)
            db.complete_transcript(
                resolved_db,
                transcript_id=transcript_id,
                duration=duration,
                detected_language=detected_language,
                segments=segments,
                chapters=generated_chapters,
            )
            logger.info(
                "Completed job %s (%s, %.1fs, %d segments, %d chapters)",
                transcript_id,
                detected_language or requested_language,
                duration,
                len(segments),
                len(generated_chapters),
            )
        except audio_processor.ExactSilenceError:
            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="no_speech",
                stage="no_speech",
                progress=None,
                error="No recognizable speech was found. The audio appears to be silent.",
            )
        except transcriber.ModelMissingError:
            logger.exception("Model missing for job %s", transcript_id)
            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="failed",
                stage="failed",
                error="Local speech recognition model is missing. Run setup_model.py first.",
            )
            audio_processor.cleanup_intermediate_files(job_media_dir)
        except audio_processor.MediaValidationError as exc:
            logger.warning("Media validation failed for job %s: %s", transcript_id, exc)
            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="failed",
                stage="failed",
                error=str(exc),
            )
            audio_processor.cleanup_intermediate_files(job_media_dir)
        except Exception:
            logger.exception("Unexpected worker error for job %s", transcript_id)
            db.update_transcript_status(
                resolved_db,
                transcript_id,
                status="failed",
                stage="failed",
                error="Transcription failed unexpectedly. Please retry or choose another file.",
            )
            audio_processor.cleanup_intermediate_files(job_media_dir)
        finally:
            transcribe_started_monotonic.pop(transcript_id, None)

    app.extensions["audixa_submit_job"] = lambda tid, lang, mode, use_cache=True: executor.submit(
        run_transcription_job, tid, lang, mode, use_cache
    )

    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_err):
        max_mb = max(1, int(app.config["MAX_FILE_BYTES"]) // (1024 * 1024))
        return _api_error(413, "payload_too_large", f"File exceeds the {max_mb} MiB upload limit.")

    @app.errorhandler(500)
    def handle_internal_error(_err):
        logger.exception("Unhandled server error on %s", request.path)
        if request.path.startswith("/api/") or request.path == "/upload":
            return _api_error(500, "internal_error", "An unexpected server error occurred.")
        return render_template("index.html", history=[], model_ready=transcriber.check_model_files(resolved_model)), 500

    @app.route("/health", methods=["GET"])
    def health():
        model_info = transcriber.get_model_status(resolved_model)
        return jsonify(
            {
                "status": "ok",
                "active_jobs": db.count_active_jobs(resolved_db),
                "max_file_bytes": int(app.config["MAX_FILE_BYTES"]),
                **model_info,
            }
        )

    @app.route("/ready", methods=["GET"])
    def readiness():
        db_ok = True
        try:
            db.count_active_jobs(resolved_db)
        except Exception:
            db_ok = False
        model_info = transcriber.get_model_status(resolved_model)
        ready = db_ok and bool(model_info["model_loaded"])
        payload = {"status": "ready" if ready else "initializing", "db_ok": db_ok, **model_info}
        return jsonify(payload), (200 if ready else 503)

    @app.route("/api/session", methods=["GET", "POST"])
    def bootstrap_session():
        sid, invalid_header = _resolve_session()
        if sid is None or invalid_header:
            sid = str(uuid.uuid4())
        token = security.sign_session_token(resolved_secret, sid)
        resp = make_response(
            jsonify(
                {
                    "session_token": token,
                    "session_ready": True,
                    "max_file_bytes": int(app.config["MAX_FILE_BYTES"]),
                }
            )
        )
        _set_session_cookie(resp, sid)
        return resp

    @app.route("/", methods=["GET"])
    def index():
        sid, _ = _resolve_session()
        new_cookie_sid: str | None = None
        if sid is None:
            sid = str(uuid.uuid4())
            new_cookie_sid = sid
        history_items = [
            _sanitize_meta_for_client(item)
            for item in db.list_history(
                resolved_db,
                limit=10,
                owner_session_id=sid,
                include_legacy=bool(app.config.get("ALLOW_LEGACY_LOCAL", False)),
            )
        ]
        model_ready = transcriber.check_model_files(resolved_model)
        resp = make_response(render_template("index.html", history=history_items, model_ready=model_ready))
        if new_cookie_sid:
            _set_session_cookie(resp, new_cookie_sid)
        return resp

    @app.route("/editor/<transcript_id>", methods=["GET"])
    def editor_page(transcript_id: str):
        _, meta, err_resp = _authorize_transcript(transcript_id, need_full=False)
        if err_resp is not None:
            return err_resp
        if meta["status"] != "completed":
            return redirect(url_for("index", job=transcript_id))
        return render_template("editor.html", transcript_id=transcript_id, meta=_sanitize_meta_for_client(meta))

    @app.route("/upload", methods=["POST"])
    def upload_file():
        sid, invalid_header = _resolve_session()
        if invalid_header:
            return _api_error(401, "unauthorized", "Invalid session token.")
        minted_cookie = False
        if sid is None:
            sid = str(uuid.uuid4())
            minted_cookie = True

        limited_session = _check_rate(
            "upload-session", sid, int(app.config["RATE_UPLOAD_PER_HOUR"]), 3600.0
        )
        if limited_session is not None:
            return limited_session
        limited_ip = _check_rate(
            "upload-ip", _client_ip(), int(app.config["RATE_UPLOAD_GLOBAL_PER_HOUR"]), 3600.0
        )
        if limited_ip is not None:
            return limited_ip

        if "file" not in request.files:
            return _api_error(400, "invalid_input", "No audio or video file was provided.")

        uploaded = request.files["file"]
        original_name = (uploaded.filename or "").strip()
        if not original_name:
            return _api_error(400, "invalid_input", "Please choose an audio or video file.")

        language = (request.form.get("language") or "auto").strip().lower()
        mode = (request.form.get("mode") or "speech").strip().lower()

        if language not in transcriber.ALLOWED_LANGUAGES:
            return _api_error(400, "invalid_input", "Selected language is not supported.")
        if mode not in transcriber.ALLOWED_MODES:
            return _api_error(400, "invalid_input", "Selected audio type must be speech or song.")

        if not audio_processor.is_allowed_extension(original_name):
            return _api_error(
                415,
                "unsupported_media",
                "Unsupported file type. Allowed formats: MP3, WAV, MP4, M4A, AAC, FLAC, OGG.",
            )

        cleanup_expired_recordings()
        max_storage = int(app.config.get("MAX_STORAGE_BYTES", 0) or 0)
        if max_storage > 0:
            used_bytes = audio_processor.get_directory_size_bytes(resolved_media)
            if resolved_upload != resolved_media:
                used_bytes += audio_processor.get_directory_size_bytes(resolved_upload)
            if used_bytes >= max_storage:
                return _api_error(
                    507,
                    "insufficient_storage",
                    "Server media storage limit reached. Please delete old recordings and retry.",
                )

        if db.count_active_jobs(resolved_db) >= MAX_QUEUE_JOBS:
            return _api_error(
                409,
                "conflict",
                "The processing queue is currently full (3 active jobs). Please wait for a job to finish.",
            )

        transcript_id = str(uuid.uuid4())
        ext = Path(original_name).suffix.lower()
        job_media_dir = audio_processor.resolve_media_dir(resolved_media, transcript_id)
        job_upload_dir = audio_processor.resolve_media_dir(resolved_upload, transcript_id)
        job_media_dir.mkdir(parents=True, exist_ok=True)
        job_upload_dir.mkdir(parents=True, exist_ok=True)
        source_path = job_upload_dir / f"source{ext}"

        def _cleanup_failed_upload() -> None:
            audio_processor.delete_media_dir(resolved_media, transcript_id)
            if resolved_upload != resolved_media:
                audio_processor.delete_media_dir(resolved_upload, transcript_id)

        try:
            uploaded.save(str(source_path))
            size_bytes = source_path.stat().st_size if source_path.is_file() else 0
            if size_bytes <= 0:
                _cleanup_failed_upload()
                return _api_error(400, "invalid_input", "Uploaded file is empty.")
            if size_bytes > int(app.config["MAX_FILE_BYTES"]):
                _cleanup_failed_upload()
                max_mb = max(1, int(app.config["MAX_FILE_BYTES"]) // (1024 * 1024))
                return _api_error(413, "payload_too_large", f"File exceeds the {max_mb} MiB upload limit.")

            duration = audio_processor.probe_audio(source_path)
        except audio_processor.MediaValidationError as exc:
            _cleanup_failed_upload()
            code = "invalid_input" if exc.status_code == 400 else "unsupported_media"
            return _api_error(exc.status_code, code, str(exc))
        except Exception:
            logger.exception("Upload validation failed")
            _cleanup_failed_upload()
            return _api_error(500, "internal_error", "Could not inspect the uploaded file.")

        display_name = Path(original_name).name[:255]
        db.create_transcript(
            resolved_db,
            transcript_id=transcript_id,
            original_name=display_name,
            requested_language=language,
            mode=mode,
            status="queued",
            stage="queued",
            progress=None,
            owner_session_id=sid,
        )
        db.update_transcript_status(
            resolved_db,
            transcript_id,
            status="queued",
            stage="queued",
            duration=duration,
        )
        app.extensions["audixa_submit_job"](transcript_id, language, mode, True)
        session_token = security.sign_session_token(resolved_secret, sid)
        resp = make_response(
            jsonify({"id": transcript_id, "status": "queued", "session_token": session_token}),
            202,
        )
        if minted_cookie:
            _set_session_cookie(resp, sid)
        return resp

    @app.route("/api/status/<transcript_id>", methods=["GET"])
    def get_status(transcript_id: str):
        _, meta, err_resp = _authorize_transcript(transcript_id, need_full=False)
        if err_resp is not None:
            return err_resp

        editor_url = url_for("editor_page", transcript_id=transcript_id) if meta["status"] == "completed" else None
        elapsed_seconds = round(_elapsed_from_iso(meta["created_at"]), 1)

        eta_seconds: float | None = None
        if meta["status"] == "processing" and meta["stage"] == "transcribing":
            pct = meta.get("progress")
            started_mono = transcribe_started_monotonic.get(transcript_id)
            if isinstance(pct, int) and pct >= 10 and started_mono is not None:
                transcribe_elapsed = max(0.5, time.monotonic() - started_mono)
                eta_seconds = round(transcribe_elapsed * (100 - pct) / pct, 1)

        return jsonify(
            {
                "id": meta["id"],
                "original_name": meta["original_name"],
                "status": meta["status"],
                "stage": meta["stage"],
                "progress": meta["progress"],
                "error": meta["error"],
                "requested_language": meta["requested_language"],
                "detected_language": meta["detected_language"],
                "mode": meta["mode"],
                "duration": meta["duration"],
                "elapsed_seconds": elapsed_seconds,
                "eta_seconds": eta_seconds,
                "editor_url": editor_url,
            }
        )

    @app.route("/api/retry/<transcript_id>", methods=["POST"])
    def retry_job(transcript_id: str):
        sid, meta, err_resp = _authorize_transcript(transcript_id, need_full=False)
        if err_resp is not None:
            return err_resp

        limited = _check_rate("upload-session", sid, int(app.config["RATE_UPLOAD_PER_HOUR"]), 3600.0)
        if limited is not None:
            return limited

        if meta["status"] in ("queued", "processing"):
            return _api_error(409, "conflict", "This recording is already being processed.")

        if db.count_active_jobs(resolved_db) >= MAX_QUEUE_JOBS:
            return _api_error(
                409,
                "conflict",
                "The processing queue is currently full (3 active jobs). Please wait.",
            )

        job_media_dir = audio_processor.resolve_media_dir(resolved_media, transcript_id)
        job_upload_dir = audio_processor.resolve_media_dir(resolved_upload, transcript_id)
        if audio_processor.find_source_file(job_upload_dir) is None and audio_processor.find_source_file(job_media_dir) is None:
            return _api_error(
                409,
                "conflict",
                "Original source file is no longer available. Please upload the file again.",
            )

        payload = request.get_json(silent=True) or {}
        language = str(payload.get("language") or meta["requested_language"]).strip().lower()
        mode = str(payload.get("mode") or meta["mode"]).strip().lower()
        if language not in transcriber.ALLOWED_LANGUAGES:
            return _api_error(400, "invalid_input", "Selected language is not supported.")
        if mode not in transcriber.ALLOWED_MODES:
            return _api_error(400, "invalid_input", "Selected audio type must be speech or song.")

        now = db.utc_now_iso()
        with db._db_session(resolved_db) as conn:
            conn.execute(
                """
                UPDATE transcripts
                SET requested_language = ?, mode = ?, status = 'queued', stage = 'queued',
                    progress = NULL, error = NULL, created_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (language, mode, now, now, transcript_id),
            )

        same_settings = language == meta["requested_language"] and mode == meta["mode"]
        app.extensions["audixa_submit_job"](transcript_id, language, mode, not same_settings)
        return jsonify({"id": transcript_id, "status": "queued"}), 202

    @app.route("/api/transcript/<transcript_id>", methods=["GET"])
    def get_transcript_payload(transcript_id: str):
        _, transcript, err_resp = _authorize_transcript(transcript_id, need_full=True)
        if err_resp is not None:
            return err_resp
        if transcript["status"] != "completed":
            return _api_error(409, "conflict", "Transcript is not ready for editing yet.")

        job_media_dir = audio_processor.resolve_media_dir(resolved_media, transcript_id)
        peaks = audio_processor.load_peaks(job_media_dir)
        media_token = security.mint_media_token(
            resolved_secret,
            transcript["owner_session_id"],
            transcript_id,
        )
        public_base = str(app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        forwarded_proto = (request.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if public_base:
            audio_url = f"{public_base}/api/audio/{transcript_id}?mt={media_token}"
        elif request.scheme == "https" or forwarded_proto == "https":
            audio_url = url_for("serve_audio", transcript_id=transcript_id, mt=media_token, _external=True, _scheme="https")
        else:
            audio_url = url_for("serve_audio", transcript_id=transcript_id, mt=media_token)

        return jsonify(
            {
                "id": transcript["id"],
                "original_name": transcript["original_name"],
                "duration": transcript["duration"],
                "requested_language": transcript["requested_language"],
                "detected_language": transcript["detected_language"],
                "mode": transcript["mode"],
                "status": transcript["status"],
                "audio_url": audio_url,
                "peaks": peaks,
                "segments": transcript["segments"],
                "chapters": transcript["chapters"],
                "created_at": transcript["created_at"],
                "updated_at": transcript["updated_at"],
            }
        )

    @app.route("/api/audio/<transcript_id>", methods=["GET"])
    def serve_audio(transcript_id: str):
        if not audio_processor.is_valid_uuid(transcript_id):
            return _api_error(404, "not_found", "Audio not found.")

        meta = db.get_transcript_meta(resolved_db, transcript_id)
        media_tok = (request.args.get("mt") or "").strip()
        authorized = False

        if media_tok:
            tok_sid = security.verify_media_token(
                resolved_secret,
                media_tok,
                transcript_id,
                max_age_seconds=int(app.config.get("MEDIA_TOKEN_TTL_SECONDS", 900)),
            )
            if tok_sid is None:
                return _api_error(401, "unauthorized", "Media link expired or invalid.")
            if meta is None or meta["status"] != "completed":
                return _api_error(404, "not_found", "Audio not found.")
            if meta["owner_session_id"] != tok_sid and not (
                bool(app.config.get("ALLOW_LEGACY_LOCAL", False)) and meta["owner_session_id"] == "legacy-local"
            ):
                return _api_error(403, "forbidden", "Media token does not match recording owner.")
            authorized = True
        else:
            sid, invalid_header = _resolve_session()
            if sid is None or invalid_header:
                return _api_error(401, "unauthorized", "Valid session required.")
            if meta is None:
                return _api_error(404, "not_found", "Audio not found.")
            if not _is_owner(meta, sid):
                return _api_error(403, "forbidden", "You do not have permission to access this audio.")
            if meta["status"] != "completed":
                return _api_error(404, "not_found", "Audio not found.")
            authorized = True

        if not authorized:
            return _api_error(401, "unauthorized", "Valid authorization required.")

        job_media_dir = audio_processor.resolve_media_dir(resolved_media, transcript_id)
        job_upload_dir = audio_processor.resolve_media_dir(resolved_upload, transcript_id)
        playback = audio_processor.get_playback_file(job_media_dir) or audio_processor.get_playback_file(job_upload_dir)
        if playback is None:
            return _api_error(404, "not_found", "Playback audio file is missing.")
        playback_path, mimetype = playback
        resp = send_file(str(playback_path), conditional=True, mimetype=mimetype)
        resp.headers["Cache-Control"] = "private, max-age=300"
        return resp

    @app.route("/api/transcript/<transcript_id>", methods=["PUT"])
    def save_transcript_segments(transcript_id: str):
        _, meta, err_resp = _authorize_transcript(transcript_id, need_full=False)
        if err_resp is not None:
            return err_resp
        if meta["status"] != "completed":
            return _api_error(409, "conflict", "Only completed transcripts can be edited.")

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("segments"), list):
            return _api_error(400, "invalid_input", "Request body must include a 'segments' list.")

        updates: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for item in payload["segments"]:
            if not isinstance(item, dict):
                return _api_error(400, "invalid_input", "Each segment entry must be an object.")
            seg_id = item.get("id")
            text = item.get("text")
            if not isinstance(seg_id, str) or not seg_id.strip():
                return _api_error(400, "invalid_input", "Each segment requires a valid 'id'.")
            if not isinstance(text, str):
                return _api_error(400, "invalid_input", "Each segment requires string 'text'.")
            cleaned_text = text.strip()
            if not cleaned_text:
                return _api_error(400, "invalid_input", "Segment text cannot be empty.")
            if len(cleaned_text) > MAX_SEGMENT_TEXT_LENGTH:
                return _api_error(400, "invalid_input", "Segment text exceeds maximum allowed length.")
            if seg_id in seen_ids:
                return _api_error(400, "invalid_input", "Duplicate segment ID in request.")
            seen_ids.add(seg_id)
            updates.append({"id": seg_id, "text": cleaned_text})

        if not updates:
            return _api_error(400, "invalid_input", "No segment updates provided.")

        try:
            saved_segments = db.update_segments(resolved_db, transcript_id, updates)
        except ValueError as exc:
            return _api_error(400, "invalid_input", str(exc))

        return jsonify({"segments": saved_segments})

    @app.route("/api/chapters/<transcript_id>", methods=["PUT"])
    def save_chapters(transcript_id: str):
        _, meta, err_resp = _authorize_transcript(transcript_id, need_full=False)
        if err_resp is not None:
            return err_resp
        if meta["status"] != "completed":
            return _api_error(409, "conflict", "Only completed transcripts can update chapters.")

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or "chapters" not in payload:
            return _api_error(400, "invalid_input", "Request body must include 'chapters'.")

        try:
            canonical = chapters.validate_chapters(payload["chapters"], float(meta["duration"]))
        except ValueError as exc:
            return _api_error(400, "invalid_input", str(exc))

        saved_chapters = db.replace_chapters(resolved_db, transcript_id, canonical)
        return jsonify({"chapters": saved_chapters})

    @app.route("/api/chapters/<transcript_id>/regenerate", methods=["POST"])
    def regenerate_chapters(transcript_id: str):
        _, transcript, err_resp = _authorize_transcript(transcript_id, need_full=True)
        if err_resp is not None:
            return err_resp
        if transcript["status"] != "completed":
            return _api_error(409, "conflict", "Only completed transcripts can regenerate chapters.")

        generated = chapters.generate_chapters(
            transcript["segments"],
            float(transcript["duration"]),
            mode=transcript["mode"],
        )
        saved_chapters = db.replace_chapters(resolved_db, transcript_id, generated)
        return jsonify({"chapters": saved_chapters})

    @app.route("/api/export/<transcript_id>/<fmt>", methods=["GET"])
    def export_transcript(transcript_id: str, fmt: str):
        _, transcript, err_resp = _authorize_transcript(transcript_id, need_full=True)
        if err_resp is not None:
            return err_resp
        if transcript["status"] != "completed":
            return _api_error(409, "conflict", "Only completed transcripts can be exported.")

        include_timestamps = request.args.get("timestamps", "0") in ("1", "true", "yes")
        try:
            data_bytes, filename, mimetype, warnings = exporter.serialize_export(
                transcript, fmt, include_timestamps=include_timestamps
            )
        except ValueError as exc:
            return _api_error(400, "invalid_input", str(exc))

        resp = send_file(
            io.BytesIO(data_bytes),
            mimetype=mimetype,
            as_attachment=True,
            download_name=filename,
        )
        if warnings:
            resp.headers["X-Audixa-Warning"] = " ".join(warnings)
        return resp

    @app.route("/api/history", methods=["GET"])
    def get_history():
        sid, invalid_header = _resolve_session()
        if sid is None or invalid_header:
            return _api_error(401, "unauthorized", "Valid session required.")
        items = [
            _sanitize_meta_for_client(item)
            for item in db.list_history(
                resolved_db,
                limit=10,
                owner_session_id=sid,
                include_legacy=bool(app.config.get("ALLOW_LEGACY_LOCAL", False)),
            )
        ]
        return jsonify({"items": items})

    @app.route("/api/transcript/<transcript_id>", methods=["DELETE"])
    def delete_transcript_session(transcript_id: str):
        _, meta, err_resp = _authorize_transcript(transcript_id, need_full=False)
        if err_resp is not None:
            return err_resp
        if meta["status"] in ("queued", "processing"):
            return _api_error(409, "conflict", "Cannot delete a job while it is queued or processing.")

        db.delete_transcript(resolved_db, transcript_id)
        audio_processor.delete_media_dir(resolved_media, transcript_id)
        if resolved_upload != resolved_media:
            audio_processor.delete_media_dir(resolved_upload, transcript_id)
        return ("", 204)

    return app


def prewarm_worker(app: Flask) -> None:
    """Optionally prewarm local Whisper model once inside the single worker."""
    model_dir = Path(app.config["MODEL_DIR"])
    auto_download = bool(app.config.get("AUTO_DOWNLOAD_MODEL", False))
    if not auto_download and not transcriber.check_model_files(model_dir):
        logger.warning("Local Whisper model not found in %s; skipping prewarm.", model_dir)
        return

    def _warm():
        t0 = time.perf_counter()
        try:
            transcriber.prewarm_model(model_dir, auto_download=auto_download)
            logger.info("Whisper model prewarmed in %.2fs", time.perf_counter() - t0)
        except Exception:
            logger.exception("Whisper model prewarm failed.")

    app.extensions["audixa_executor"].submit(_warm)


if __name__ == "__main__":
    application = create_app()
    prewarm_worker(application)
    port = int(os.environ.get("AUDIXA_PORT") or os.environ.get("PORT", 5000))
    host = os.environ.get("AUDIXA_HOST", "127.0.0.1")
    application.run(host=host, port=port, debug=False, use_reloader=False)
