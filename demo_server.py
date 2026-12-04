"""Windows production-mode Waitress server entrypoint for free Vercel + Cloudflare Tunnel demo."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from waitress import serve

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Configure strictly isolated demo storage BEFORE importing/creating app so local data/ is untouched.
DEMO_DATA_DIR = Path(os.environ.get("AUDIXA_DATA_DIR", str(PROJECT_ROOT / "demo_data")))
os.environ["AUDIXA_ENV"] = "production"
os.environ["AUDIXA_TRUST_PROXY"] = "1"
os.environ["AUDIXA_DATA_DIR"] = str(DEMO_DATA_DIR)
os.environ.setdefault("DATABASE_PATH", str(DEMO_DATA_DIR / "audixa_demo.db"))
os.environ.setdefault("AUDIXA_UPLOAD_DIR", str(DEMO_DATA_DIR / "uploads"))
os.environ.setdefault("AUDIXA_MEDIA_DIR", str(DEMO_DATA_DIR / "processed"))
os.environ.setdefault("AUDIXA_CACHE_DIR", str(DEMO_DATA_DIR / "cache"))
os.environ.setdefault("AUDIXA_MODEL_DIR", str(PROJECT_ROOT / "models" / "small"))
os.environ["AUDIXA_ALLOW_LEGACY_LOCAL"] = "0"
os.environ["AUDIXA_AUTO_DOWNLOAD_MODEL"] = "0"
os.environ.setdefault("AUDIXA_RETENTION_HOURS", "24")
# Conservative 80 MiB cap fits comfortably under Cloudflare Quick Tunnel's 100 MB request-body ceiling.
os.environ.setdefault("AUDIXA_MAX_FILE_BYTES", str(80 * 1024 * 1024))
os.environ.setdefault("AUDIXA_MAX_STORAGE_BYTES", str(2 * 1024 * 1024 * 1024))
os.environ.setdefault("AUDIXA_HOST", "127.0.0.1")
os.environ.setdefault("AUDIXA_PORT", "5001")

import app as audixa_app  # noqa: E402
import transcriber  # noqa: E402

logger = logging.getLogger("audixa.demo")


def main() -> None:
    model_dir = transcriber.resolve_model_dir()
    if not transcriber.check_model_files(model_dir):
        print(
            f"[ERROR] Faster-Whisper 'small' model not found in {model_dir}.\n"
            "Run: .\\.venv\\Scripts\\python.exe scripts\\setup_model.py",
            file=sys.stderr,
        )
        raise SystemExit(1)

    DEMO_DATA_DIR.mkdir(parents=True, exist_ok=True)
    application = audixa_app.create_app()
    audixa_app.prewarm_worker(application)

    host = os.environ["AUDIXA_HOST"]
    port = int(os.environ["AUDIXA_PORT"])
    max_body = int(application.config["MAX_CONTENT_LENGTH"])
    max_mb = int(application.config["MAX_FILE_BYTES"]) // (1024 * 1024)

    logger.info(
        "Audixa Windows demo server starting on http://%s:%d (Waitress 1 process, 8 threads)",
        host,
        port,
    )
    logger.info("Health check: http://%s:%d/health | Readiness: http://%s:%d/ready", host, port, host, port)
    logger.info("Isolated demo storage: %s (legacy_local=0, retention=%.0fh, max_upload=%d MiB)",
                DEMO_DATA_DIR, float(application.config["RETENTION_HOURS"]), max_mb)
    logger.info("Allowed CORS origins: %s", ", ".join(sorted(application.config["ALLOWED_ORIGINS"])))

    serve(
        application,
        host=host,
        port=port,
        threads=8,
        max_request_body_size=max_body,
        channel_timeout=120,
        trusted_proxy="127.0.0.1",
        trusted_proxy_count=1,
        trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"},
        clear_untrusted_proxy_headers=True,
        ident="audixa-demo",
    )


if __name__ == "__main__":
    main()
