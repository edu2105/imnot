"""
Session store: SQLite-backed persistence for payloads and sessions.

Responsibilities:
- Initialize and migrate the SQLite schema on startup.
- Store and retrieve global payloads keyed by (partner, datapoint).
- Create sessions and store per-session payloads keyed by (session_id, partner, datapoint).
- Look up the correct payload for an incoming request given an optional session_id.
- Map async request UUIDs to their originating session so fetch steps can resolve the right payload
  (the polling handlers use the stored session, not the header of the fetch request).
- List active sessions for the admin API.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = Path("imnot.db")


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_DDL = """
CREATE TABLE IF NOT EXISTS global_payloads (
    partner     TEXT NOT NULL,
    datapoint   TEXT NOT NULL,
    payload     TEXT NOT NULL,           -- JSON blob
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (partner, datapoint)
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id  TEXT NOT NULL,           -- one session can hold payloads for several datapoints
    partner     TEXT NOT NULL,
    datapoint   TEXT NOT NULL,
    payload     TEXT NOT NULL,           -- JSON blob
    created_at  TEXT NOT NULL,
    last_used   TEXT,
    PRIMARY KEY (session_id, partner, datapoint)
);

CREATE TABLE IF NOT EXISTS async_requests (
    uuid        TEXT PRIMARY KEY,
    partner     TEXT NOT NULL,
    datapoint   TEXT NOT NULL,
    session_id  TEXT,                    -- NULL for global-mode requests
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS push_requests (
    uuid            TEXT PRIMARY KEY,
    partner         TEXT NOT NULL,
    datapoint       TEXT NOT NULL,
    session_id      TEXT,               -- NULL for global-mode requests
    callback_url    TEXT NOT NULL,
    callback_method TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paginated_cursors (
    cursor_id   TEXT PRIMARY KEY,
    partner     TEXT NOT NULL,
    datapoint   TEXT NOT NULL,
    session_id  TEXT,              -- NULL for global-mode
    offset_val  INTEGER NOT NULL,  -- logical position this cursor points to
    created_at  TEXT NOT NULL,
    expires_at  TEXT               -- NULL means no TTL
);

-- Request journal: what consumers sent to the mock routes (newest JOURNAL_MAX_ENTRIES kept).
CREATE TABLE IF NOT EXISTS request_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    partner     TEXT,              -- NULL when the request matched no mock route
    datapoint   TEXT,
    session_id  TEXT,
    method      TEXT NOT NULL,
    path        TEXT NOT NULL,
    query       TEXT NOT NULL,
    headers     TEXT NOT NULL,     -- JSON object, secrets redacted
    body        TEXT NOT NULL,
    body_truncated INTEGER NOT NULL,
    status      INTEGER
);
"""

JOURNAL_MAX_ENTRIES = 1000
# Rows kept in async_requests, push_requests and paginated_cursors. Any consumer can create them without
# a key, so they are capped like the journal. An id or cursor older than the newest MAX_TRACKED_ROWS of
# its table answers like one that never existed (404 / invalid cursor).
MAX_TRACKED_ROWS = 10_000


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class SessionStore:
    """Thin synchronous wrapper around a SQLite database.

    All methods are synchronous and safe to call from FastAPI route handlers
    via `run_in_executor` if async is needed, or directly inside sync routes.
    """

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def init(self) -> None:
        """Open the database connection and create tables if they don't exist."""
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # Migrate poll_requests → async_requests for existing databases
        try:
            old_table = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='poll_requests'"
            ).fetchone()
            if old_table:
                self._conn.execute("ALTER TABLE poll_requests RENAME TO async_requests")
                self._conn.commit()
                logger.info("Migrated poll_requests table to async_requests")
        except sqlite3.OperationalError as exc:
            logger.warning("Could not migrate poll_requests table: %s", exc)
        try:
            self._conn.execute("ALTER TABLE sessions ADD COLUMN last_used TEXT")
            self._conn.commit()
            logger.info("Migrated sessions table: added last_used column")
        except sqlite3.OperationalError:
            pass
        self._migrate_sessions_primary_key()
        self._conn.executescript(_DDL)
        self._conn.commit()
        logger.info("Session store initialised at %s", self.db_path)

    def _migrate_sessions_primary_key(self) -> None:
        """Older DBs keyed sessions by session_id alone; re-key them by (session_id, partner, datapoint).

        SQLite cannot change a primary key in place, so the rows are copied to a new table inside one
        explicit transaction (Python's sqlite3 would otherwise auto-commit the RENAME and CREATE, and a
        crash mid-way would orphan the old rows). Runs only when the old single-column key is detected.
        On failure everything is rolled back and init() raises, rather than starting with lost sessions.
        """
        assert self._conn is not None  # nosec B101
        pk_columns = [row["name"] for row in self._conn.execute("PRAGMA table_info(sessions)") if row["pk"]]
        if pk_columns != ["session_id"]:
            return  # new DB (table not created yet) or already migrated
        conn = self._conn
        conn.execute("BEGIN")
        try:
            conn.execute("ALTER TABLE sessions RENAME TO sessions_v1")
            conn.execute(
                """
                CREATE TABLE sessions (
                    session_id  TEXT NOT NULL,
                    partner     TEXT NOT NULL,
                    datapoint   TEXT NOT NULL,
                    payload     TEXT NOT NULL,
                    created_at  TEXT NOT NULL,
                    last_used   TEXT,
                    PRIMARY KEY (session_id, partner, datapoint)
                )
                """
            )
            conn.execute(
                "INSERT INTO sessions (session_id, partner, datapoint, payload, created_at, last_used) "
                "SELECT session_id, partner, datapoint, payload, created_at, last_used FROM sessions_v1"
            )
            conn.execute("DROP TABLE sessions_v1")
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise RuntimeError(f"Could not migrate the sessions table in {self.db_path}; it was left unchanged: {exc}")
        logger.info("Migrated sessions table: key is now (session_id, partner, datapoint)")

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    @contextmanager
    def _cursor(self) -> Generator[sqlite3.Cursor, None, None]:
        assert self._conn is not None, "SessionStore.init() must be called before use"  # nosec B101
        cur = self._conn.cursor()
        try:
            yield cur
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        finally:
            cur.close()

    # ------------------------------------------------------------------
    # Global payloads
    # ------------------------------------------------------------------

    def store_global_payload(self, partner: str, datapoint: str, payload: dict[str, Any]) -> None:
        """Upsert a global payload for (partner, datapoint). Last write wins."""
        now = _now()
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO global_payloads (partner, datapoint, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (partner, datapoint) DO UPDATE
                    SET payload = excluded.payload,
                        updated_at = excluded.updated_at
                """,
                (partner, datapoint, json.dumps(payload), now),
            )
        logger.debug("Stored global payload for %s/%s", partner, datapoint)

    # ------------------------------------------------------------------
    # Session payloads
    # ------------------------------------------------------------------

    def store_session_payload(
        self, partner: str, datapoint: str, payload: dict[str, Any], session_id: str | None = None
    ) -> str:
        """Store a session payload for (partner, datapoint). Returns the session_id.

        Without *session_id* a new session is created. With one, this datapoint is added to (or
        replaced in) that session, so one X-Imnot-Session can cover several datapoints.
        """
        session_id = session_id or _new_id()
        now = _now()
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT OR REPLACE INTO sessions (session_id, partner, datapoint, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, partner, datapoint, json.dumps(payload), now),
            )
        logger.debug("Stored session payload for %s/%s → session %s", partner, datapoint, session_id)
        return session_id

    # ------------------------------------------------------------------
    # Async request tracking
    # ------------------------------------------------------------------

    def register_async_request(self, partner: str, datapoint: str, session_id: str | None) -> str:
        """Record a new async request (submit step). Returns the generated UUID."""
        async_uuid = _new_id()
        now = _now()
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO async_requests (uuid, partner, datapoint, session_id, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (async_uuid, partner, datapoint, session_id, now),
            )
            _drop_oldest_rows(cur, "async_requests")
        logger.debug("Registered async request %s for %s/%s", async_uuid, partner, datapoint)
        return async_uuid

    def get_async_request(self, async_uuid: str) -> sqlite3.Row | None:
        """Return the async_requests row for a UUID, or None if not found."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM async_requests WHERE uuid = ?", (async_uuid,))
            return cur.fetchone()

    # ------------------------------------------------------------------
    # Push request tracking
    # ------------------------------------------------------------------

    def store_push_request(
        self,
        partner: str,
        datapoint: str,
        session_id: str | None,
        callback_url: str,
        callback_method: str,
    ) -> str:
        """Record a new push submit request. Returns the generated UUID."""
        push_uuid = _new_id()
        now = _now()
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO push_requests
                    (uuid, partner, datapoint, session_id, callback_url, callback_method, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (push_uuid, partner, datapoint, session_id, callback_url, callback_method, now),
            )
            _drop_oldest_rows(cur, "push_requests")
        logger.debug(
            "Stored push request %s for %s/%s → %s",
            push_uuid,
            partner,
            datapoint,
            callback_url,
        )
        return push_uuid

    def get_push_request(self, push_uuid: str) -> sqlite3.Row | None:
        """Return the push_requests row for a UUID, or None if not found."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM push_requests WHERE uuid = ?", (push_uuid,))
            return cur.fetchone()

    # ------------------------------------------------------------------
    # Payload resolution
    # ------------------------------------------------------------------

    def resolve_payload(self, partner: str, datapoint: str, session_id: str | None) -> dict[str, Any] | None:
        """Return the payload for the given (partner, datapoint), respecting session priority.

        Resolution order:
        1. If session_id is provided → look up session payload → return None if not found.
        2. If no session_id → look up global payload → return None if not found.
        """
        with self._cursor() as cur:
            if session_id:
                cur.execute(
                    "SELECT payload FROM sessions WHERE session_id = ? AND partner = ? AND datapoint = ?",
                    (session_id, partner, datapoint),
                )
                row = cur.fetchone()
                if row is not None:
                    cur.execute(
                        "UPDATE sessions SET last_used = ? WHERE session_id = ? AND partner = ? AND datapoint = ?",
                        (_now(), session_id, partner, datapoint),
                    )
            else:
                cur.execute(
                    "SELECT payload FROM global_payloads WHERE partner = ? AND datapoint = ?",
                    (partner, datapoint),
                )
                row = cur.fetchone()

        if row is None:
            return None
        return json.loads(row["payload"])

    # ------------------------------------------------------------------
    # Admin queries
    # ------------------------------------------------------------------

    def get_global_payload(self, partner: str, datapoint: str) -> dict[str, Any] | None:
        """Return the current global payload for (partner, datapoint), or None if not set."""
        with self._cursor() as cur:
            cur.execute(
                "SELECT payload, updated_at FROM global_payloads WHERE partner = ? AND datapoint = ?",
                (partner, datapoint),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return {"payload": json.loads(row["payload"]), "updated_at": row["updated_at"]}

    def get_session_payload(
        self, session_id: str, partner: str | None = None, datapoint: str | None = None
    ) -> dict[str, Any] | None:
        """Return the payload and metadata for a session_id (for one datapoint if given), or None."""
        query = "SELECT session_id, partner, datapoint, payload, created_at FROM sessions WHERE session_id = ?"
        params: list[Any] = [session_id]
        if partner is not None and datapoint is not None:
            query += " AND partner = ? AND datapoint = ?"
            params += [partner, datapoint]
        with self._cursor() as cur:
            cur.execute(query, params)
            row = cur.fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "partner": row["partner"],
            "datapoint": row["datapoint"],
            "payload": json.loads(row["payload"]),
            "created_at": row["created_at"],
        }

    def list_sessions(self) -> list[dict[str, Any]]:
        """Return all sessions ordered by creation time descending."""
        with self._cursor() as cur:
            cur.execute(
                "SELECT session_id, partner, datapoint, created_at, last_used FROM sessions ORDER BY created_at DESC"
            )
            return [dict(row) for row in cur.fetchall()]

    # ------------------------------------------------------------------
    # Request journal
    # ------------------------------------------------------------------

    def log_request(self, entry: dict[str, Any]) -> None:
        """Append one journal entry and drop the oldest beyond ``JOURNAL_MAX_ENTRIES``."""
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO request_log (received_at, partner, datapoint, session_id, method, path, query, "
                "headers, body, body_truncated, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _now(),
                    entry.get("partner"),
                    entry.get("datapoint"),
                    entry.get("session_id"),
                    entry["method"],
                    entry["path"],
                    entry.get("query", ""),
                    json.dumps(entry.get("headers", {})),
                    entry.get("body", ""),
                    int(bool(entry.get("body_truncated"))),
                    entry.get("status"),
                ),
            )
            cur.execute("DELETE FROM request_log WHERE id <= ?", (cur.lastrowid - JOURNAL_MAX_ENTRIES,))

    def list_requests(
        self,
        partner: str | None = None,
        datapoint: str | None = None,
        session_id: str | None = None,
        method: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return journal entries, newest first, filtered by any of the given fields."""
        clauses, params = [], []
        for column, value in (("partner", partner), ("datapoint", datapoint), ("session_id", session_id)):
            if value is not None:
                clauses.append(f"{column} = ?")  # nosec B608 — column names are fixed literals
                params.append(value)
        if method is not None:
            clauses.append("method = ?")
            params.append(method.upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._cursor() as cur:
            cur.execute(
                f"SELECT * FROM request_log {where} ORDER BY id DESC LIMIT ?",  # nosec B608
                (*params, limit),
            )
            rows = [dict(row) for row in cur.fetchall()]
        for row in rows:
            row["headers"] = json.loads(row["headers"])
            row["body_truncated"] = bool(row["body_truncated"])
        return rows

    def clear_requests(self, session_id: str | None = None) -> int:
        """Delete journal entries (all, or one session's). Returns the number deleted."""
        with self._cursor() as cur:
            if session_id is None:
                cur.execute("DELETE FROM request_log")
            else:
                cur.execute("DELETE FROM request_log WHERE session_id = ?", (session_id,))
            return cur.rowcount

    def delete_session(self, session_id: str) -> bool:
        """Delete a single session by ID. Returns True if deleted, False if not found."""
        with self._cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            return cur.rowcount > 0

    def clear_sessions(self) -> int:
        """Delete all sessions. Returns the number of rows deleted."""
        with self._cursor() as cur:
            cur.execute("DELETE FROM sessions")
            return cur.rowcount

    # ------------------------------------------------------------------
    # Cursor tracking (paginated cursor style)
    # ------------------------------------------------------------------

    def store_cursor(
        self,
        partner: str,
        datapoint: str,
        session_id: str | None,
        offset: int,
        ttl_seconds: int = 3600,
    ) -> str:
        """Insert a cursor row pointing to *offset*. Returns the cursor UUID.

        If *ttl_seconds* is 0, *expires_at* is stored as NULL (never expires).
        """
        cursor_id = _new_id()
        now = _now()
        if ttl_seconds == 0:
            expires_at = None
        else:
            from datetime import timedelta

            dt_now = datetime.fromisoformat(now)
            expires_at = (dt_now + timedelta(seconds=ttl_seconds)).isoformat()
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO paginated_cursors
                    (cursor_id, partner, datapoint, session_id, offset_val, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cursor_id, partner, datapoint, session_id, offset, now, expires_at),
            )
            _drop_oldest_rows(cur, "paginated_cursors")  # expire_cursors drops the expired; ttl 0 never expires
        return cursor_id

    def resolve_cursor(self, cursor_id: str, partner: str | None = None, datapoint: str | None = None) -> int | None:
        """Return *offset_val* for a cursor, or None if expired or unknown.

        With *partner* and *datapoint*, a cursor issued by another datapoint is unknown too.
        """
        now = _now()
        sql = "SELECT offset_val, expires_at FROM paginated_cursors WHERE cursor_id = ?"
        params: tuple = (cursor_id,)
        if partner is not None and datapoint is not None:
            sql += " AND partner = ? AND datapoint = ?"
            params += (partner, datapoint)
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        if row is None:
            return None
        if row["expires_at"] is not None and row["expires_at"] < now:
            return None
        return row["offset_val"]

    def expire_cursors(self, before: str) -> int:
        """Delete cursor rows whose *expires_at* is earlier than *before*.

        Returns the number of rows deleted.
        """
        with self._cursor() as cur:
            cur.execute(
                "DELETE FROM paginated_cursors WHERE expires_at IS NOT NULL AND expires_at < ?",
                (before,),
            )
            return cur.rowcount


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _drop_oldest_rows(cur: sqlite3.Cursor, table: str) -> None:
    """After an INSERT on *cur*: keep the newest ``MAX_TRACKED_ROWS`` rows of *table*.

    Uses SQLite's implicit ``rowid`` (a new row gets a higher one than every row in the table), so
    there is no schema change.
    """
    assert table in ("async_requests", "push_requests", "paginated_cursors")  # nosec B101
    cur.execute(f"DELETE FROM {table} WHERE rowid <= ?", ((cur.lastrowid or 0) - MAX_TRACKED_ROWS,))  # nosec B608


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())
