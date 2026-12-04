"""Stateless HMAC session tokens, scoped media URLs, rate limiting, and CORS helpers."""

from __future__ import annotations

import os
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

from itsdangerous import BadSignature, SignatureExpired, URLSafeSerializer, URLSafeTimedSerializer


SESSION_SALT = "audixa-session-v1"
MEDIA_SALT = "audixa-media-v1"


def resolve_secret_key(data_dir: Path, testing: bool = False, configured_key: str | None = None) -> str:
    """Resolve HMAC signing secret from config/env or persist a local dev key outside Git."""
    if configured_key and configured_key.strip():
        return configured_key.strip()
    env_key = os.environ.get("AUDIXA_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    if testing:
        return secrets.token_hex(32)

    key_file = data_dir / ".secret_key"
    try:
        if key_file.is_file():
            existing = key_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing
        data_dir.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_hex(32)
        key_file.write_text(generated, encoding="utf-8")
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return generated
    except OSError:
        return secrets.token_hex(32)


def sign_session_token(secret_key: str, session_id: str) -> str:
    """Create a tamper-evident anonymous visitor session token."""
    serializer = URLSafeSerializer(secret_key, salt=SESSION_SALT)
    return serializer.dumps({"sid": session_id})


def verify_session_token(secret_key: str, token: str) -> str | None:
    """Validate a visitor session token and return its session_id, or None if invalid."""
    if not token:
        return None
    serializer = URLSafeSerializer(secret_key, salt=SESSION_SALT)
    try:
        data = serializer.loads(token)
        sid = data.get("sid") if isinstance(data, dict) else None
        if isinstance(sid, str):
            uuid.UUID(sid)
            return sid
    except (BadSignature, ValueError, TypeError):
        return None
    return None


def mint_media_token(secret_key: str, session_id: str, transcript_id: str) -> str:
    """Mint a short-lived, recording-scoped token for cross-origin <audio> range requests."""
    serializer = URLSafeTimedSerializer(secret_key, salt=MEDIA_SALT)
    return serializer.dumps({"sid": session_id, "tid": transcript_id})


def verify_media_token(
    secret_key: str,
    token: str,
    transcript_id: str,
    max_age_seconds: int = 900,
) -> str | None:
    """Verify a short-lived scoped media token against the target transcript_id."""
    if not token:
        return None
    serializer = URLSafeTimedSerializer(secret_key, salt=MEDIA_SALT)
    try:
        data = serializer.loads(token, max_age=max_age_seconds)
        if not isinstance(data, dict):
            return None
        if data.get("tid") != transcript_id:
            return None
        sid = data.get("sid")
        if isinstance(sid, str) and sid:
            return sid
    except (SignatureExpired, BadSignature, ValueError, TypeError):
        return None
    return None


def parse_allowed_origins(raw_origins: str | None) -> set[str]:
    """Parse exact CORS allowed origins from comma-separated configuration."""
    defaults = {"http://127.0.0.1:5000", "http://localhost:5000"}
    if not raw_origins:
        return defaults
    parsed = {item.strip().rstrip("/") for item in raw_origins.split(",") if item.strip()}
    return {origin for origin in parsed if origin != "*"} or defaults


class SlidingWindowLimiter:
    """Thread-safe in-memory sliding window rate limiter for single-worker deployments."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_seconds: float) -> tuple[bool, int]:
        """Record request if within limit, or return (False, retry_after_seconds)."""
        if limit <= 0 or window_seconds <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0
