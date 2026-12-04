"""SQLite persistence layer for Audixa."""

from __future__ import annotations

import contextlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS transcripts (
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
    owner_session_id TEXT NOT NULL DEFAULT 'legacy-local',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    transcript_id TEXT NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    start_time REAL NOT NULL CHECK(start_time >= 0),
    end_time REAL NOT NULL CHECK(end_time > start_time),
    text TEXT NOT NULL,
    review INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chapters (
    id TEXT PRIMARY KEY,
    transcript_id TEXT NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    start_time REAL NOT NULL CHECK(start_time >= 0),
    end_time REAL NOT NULL CHECK(end_time > start_time),
    title TEXT NOT NULL,
    UNIQUE(transcript_id, start_time)
);
CREATE INDEX IF NOT EXISTS idx_seg_time ON segments(transcript_id, start_time);
CREATE INDEX IF NOT EXISTS idx_ch_time ON chapters(transcript_id, start_time);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    """Create a configured SQLite connection with foreign keys and WAL mode."""
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextlib.contextmanager
def _db_session(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """Open a transactional SQLite connection and always close the handle on exit."""
    conn = get_connection(db_path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(db_path: Path | str) -> None:
    """Initialize SQLite database tables, indexes, and lightweight migrations."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _db_session(path) as conn:
        conn.executescript(SCHEMA_SQL)
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(transcripts)").fetchall()}
        if "owner_session_id" not in cols:
            conn.execute(
                "ALTER TABLE transcripts ADD COLUMN owner_session_id TEXT NOT NULL DEFAULT 'legacy-local'"
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tr_owner_updated ON transcripts(owner_session_id, updated_at DESC)"
        )


def create_transcript(
    db_path: Path | str,
    transcript_id: str,
    original_name: str,
    requested_language: str,
    mode: str,
    status: str = "queued",
    stage: str = "queued",
    progress: int | None = None,
    owner_session_id: str = "legacy-local",
) -> dict[str, Any]:
    """Insert a new transcript job record."""
    now = utc_now_iso()
    with _db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO transcripts (
                id, original_name, duration, requested_language, detected_language,
                mode, status, stage, progress, error, owner_session_id, created_at, updated_at
            ) VALUES (?, ?, 0, ?, NULL, ?, ?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                transcript_id,
                original_name,
                requested_language,
                mode,
                status,
                stage,
                progress,
                owner_session_id,
                now,
                now,
            ),
        )
    return get_transcript_meta(db_path, transcript_id)  # type: ignore[return-value]


def update_transcript_status(
    db_path: Path | str,
    transcript_id: str,
    status: str,
    stage: str | None = None,
    progress: int | None = None,
    error: str | None = None,
    duration: float | None = None,
    detected_language: str | None = None,
) -> None:
    """Update job lifecycle status and optional progress/metadata fields."""
    fields = ["status = ?", "updated_at = ?"]
    values: list[Any] = [status, utc_now_iso()]

    if stage is not None:
        fields.append("stage = ?")
        values.append(stage)
    if progress is not None:
        fields.append("progress = ?")
        values.append(progress)
    elif status in ("queued",) or stage in ("preparing", "loading_model"):
        fields.append("progress = NULL")
    if error is not None:
        fields.append("error = ?")
        values.append(error)
    elif status in ("queued", "processing", "completed"):
        fields.append("error = NULL")
    if duration is not None:
        fields.append("duration = ?")
        values.append(round(float(duration), 3))
    if detected_language is not None:
        fields.append("detected_language = ?")
        values.append(detected_language)

    values.append(transcript_id)
    with _db_session(db_path) as conn:
        conn.execute(
            f"UPDATE transcripts SET {', '.join(fields)} WHERE id = ?",
            tuple(values),
        )


def mark_interrupted_jobs_failed(db_path: Path | str) -> int:
    """Mark any previously queued or processing jobs as failed on startup."""
    now = utc_now_iso()
    with _db_session(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE transcripts
            SET status = 'failed',
                stage = 'failed',
                progress = NULL,
                error = 'Processing was interrupted by a server restart. Please retry or upload again.',
                updated_at = ?
            WHERE status IN ('queued', 'processing')
            """,
            (now,),
        )
        return cur.rowcount


def complete_transcript(
    db_path: Path | str,
    transcript_id: str,
    duration: float,
    detected_language: str | None,
    segments: list[dict[str, Any]],
    chapters: list[dict[str, Any]],
) -> None:
    """Atomically store segments and chapters and mark the transcript completed."""
    now = utc_now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM segments WHERE transcript_id = ?", (transcript_id,))
        conn.execute("DELETE FROM chapters WHERE transcript_id = ?", (transcript_id,))
        conn.executemany(
            """
            INSERT INTO segments (id, transcript_id, start_time, end_time, text, review)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    seg["id"],
                    transcript_id,
                    round(float(seg["start"]), 3),
                    round(float(seg["end"]), 3),
                    seg["text"],
                    1 if seg.get("review") else 0,
                )
                for seg in segments
            ],
        )
        conn.executemany(
            """
            INSERT INTO chapters (id, transcript_id, start_time, end_time, title)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    ch["id"],
                    transcript_id,
                    round(float(ch["start"]), 3),
                    round(float(ch["end"]), 3),
                    ch["title"],
                )
                for ch in chapters
            ],
        )
        conn.execute(
            """
            UPDATE transcripts
            SET duration = ?,
                detected_language = ?,
                status = 'completed',
                stage = 'completed',
                progress = 100,
                error = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (round(float(duration), 3), detected_language, now, transcript_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _row_to_meta(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "original_name": row["original_name"],
        "duration": float(row["duration"] or 0.0),
        "requested_language": row["requested_language"],
        "detected_language": row["detected_language"],
        "mode": row["mode"],
        "status": row["status"],
        "stage": row["stage"],
        "progress": row["progress"],
        "error": row["error"],
        "owner_session_id": row["owner_session_id"] if "owner_session_id" in row.keys() else "legacy-local",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_transcript_meta(db_path: Path | str, transcript_id: str) -> dict[str, Any] | None:
    """Fetch transcript metadata row by ID."""
    with _db_session(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM transcripts WHERE id = ?",
            (transcript_id,),
        ).fetchone()
        return _row_to_meta(row) if row is not None else None


def get_transcript(db_path: Path | str, transcript_id: str) -> dict[str, Any] | None:
    """Fetch transcript metadata along with ordered segments and chapters."""
    with _db_session(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM transcripts WHERE id = ?",
            (transcript_id,),
        ).fetchone()
        if row is None:
            return None

        seg_rows = conn.execute(
            """
            SELECT id, start_time, end_time, text, review
            FROM segments
            WHERE transcript_id = ?
            ORDER BY start_time ASC
            """,
            (transcript_id,),
        ).fetchall()

        ch_rows = conn.execute(
            """
            SELECT id, start_time, end_time, title
            FROM chapters
            WHERE transcript_id = ?
            ORDER BY start_time ASC
            """,
            (transcript_id,),
        ).fetchall()

    result = _row_to_meta(row)
    result["segments"] = [
        {
            "id": s["id"],
            "start": float(s["start_time"]),
            "end": float(s["end_time"]),
            "text": s["text"],
            "review": bool(s["review"]),
        }
        for s in seg_rows
    ]
    result["chapters"] = [
        {
            "id": c["id"],
            "start": float(c["start_time"]),
            "end": float(c["end_time"]),
            "title": c["title"],
        }
        for c in ch_rows
    ]
    return result


def count_active_jobs(db_path: Path | str) -> int:
    """Return the count of queued or currently processing jobs."""
    with _db_session(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM transcripts WHERE status IN ('queued', 'processing')"
        ).fetchone()
        return int(row["cnt"]) if row is not None else 0


def list_history(
    db_path: Path | str,
    limit: int = 10,
    owner_session_id: str | None = None,
    include_legacy: bool = False,
) -> list[dict[str, Any]]:
    """Return recent transcripts sorted by updated_at descending, scoped to session when set."""
    with _db_session(db_path) as conn:
        if owner_session_id is not None:
            if include_legacy:
                rows = conn.execute(
                    """
                    SELECT * FROM transcripts
                    WHERE owner_session_id = ? OR owner_session_id = 'legacy-local'
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT ?
                    """,
                    (owner_session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM transcripts
                    WHERE owner_session_id = ?
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT ?
                    """,
                    (owner_session_id, limit),
                ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM transcripts
                ORDER BY updated_at DESC, created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
    return [_row_to_meta(row) for row in rows]


def list_expired_cleanup_candidates(db_path: Path | str, older_than_iso: str) -> list[str]:
    """Return IDs of non-active, non-legacy recordings older than retention threshold."""
    with _db_session(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id FROM transcripts
            WHERE status NOT IN ('queued', 'processing')
              AND owner_session_id != 'legacy-local'
              AND updated_at < ?
            ORDER BY updated_at ASC
            """,
            (older_than_iso,),
        ).fetchall()
    return [row["id"] for row in rows]


def update_segments(
    db_path: Path | str,
    transcript_id: str,
    updates: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Validate ownership and update segment text in a single transaction."""
    now = utc_now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN")
        existing_rows = conn.execute(
            "SELECT id FROM segments WHERE transcript_id = ?",
            (transcript_id,),
        ).fetchall()
        existing_ids = {r["id"] for r in existing_rows}

        for item in updates:
            if item["id"] not in existing_ids:
                raise ValueError(f"Unknown segment ID for transcript: {item['id']}")

        for item in updates:
            conn.execute(
                "UPDATE segments SET text = ? WHERE id = ? AND transcript_id = ?",
                (item["text"], item["id"], transcript_id),
            )

        conn.execute(
            "UPDATE transcripts SET updated_at = ? WHERE id = ?",
            (now, transcript_id),
        )
        conn.commit()

        saved_rows = conn.execute(
            """
            SELECT id, start_time, end_time, text, review
            FROM segments
            WHERE transcript_id = ?
            ORDER BY start_time ASC
            """,
            (transcript_id,),
        ).fetchall()
        return [
            {
                "id": s["id"],
                "start": float(s["start_time"]),
                "end": float(s["end_time"]),
                "text": s["text"],
                "review": bool(s["review"]),
            }
            for s in saved_rows
        ]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def replace_chapters(
    db_path: Path | str,
    transcript_id: str,
    chapters_list: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Replace all chapters for a transcript in a single transaction."""
    now = utc_now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM chapters WHERE transcript_id = ?", (transcript_id,))
        conn.executemany(
            """
            INSERT INTO chapters (id, transcript_id, start_time, end_time, title)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    ch["id"],
                    transcript_id,
                    round(float(ch["start"]), 3),
                    round(float(ch["end"]), 3),
                    ch["title"],
                )
                for ch in chapters_list
            ],
        )
        conn.execute(
            "UPDATE transcripts SET updated_at = ? WHERE id = ?",
            (now, transcript_id),
        )
        conn.commit()

        saved_rows = conn.execute(
            """
            SELECT id, start_time, end_time, title
            FROM chapters
            WHERE transcript_id = ?
            ORDER BY start_time ASC
            """,
            (transcript_id,),
        ).fetchall()
        return [
            {
                "id": c["id"],
                "start": float(c["start_time"]),
                "end": float(c["end_time"]),
                "title": c["title"],
            }
            for c in saved_rows
        ]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_transcript(db_path: Path | str, transcript_id: str) -> bool:
    """Delete a transcript record and cascade to its segments and chapters."""
    with _db_session(db_path) as conn:
        cur = conn.execute("DELETE FROM transcripts WHERE id = ?", (transcript_id,))
        return cur.rowcount > 0
