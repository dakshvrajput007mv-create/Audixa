"""Production WSGI entrypoint for Gunicorn (single worker process, multi-threaded I/O)."""

from __future__ import annotations

from app import create_app, prewarm_worker

app = create_app()
prewarm_worker(app)
