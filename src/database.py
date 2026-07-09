"""SQLite setup and queries.

Schema:
- channels: channels/groups registered for tracking. `status` supports the
  future discovery flow (a discovered channel starts as 'pending_approval'
  until manually approved); `channel_type` distinguishes the discovery feed
  from company-specific channels.
- messages: raw messages, one row per (channel, telegram message id). Channel
  id and name are also stored directly on each message (denormalized) so a
  message row is self-describing without a join.
"""

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL UNIQUE,
    name TEXT NOT NULL,
    username TEXT,
    channel_type TEXT NOT NULL DEFAULT 'discovery'
        CHECK (channel_type IN ('discovery', 'company')),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'pending_approval', 'ignored')),
    last_synced_message_id INTEGER,
    last_extracted_message_id INTEGER,
    discovered_from_message_id INTEGER,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL REFERENCES channels(id),
    channel_telegram_id INTEGER NOT NULL,
    channel_name TEXT NOT NULL,
    telegram_message_id INTEGER NOT NULL,
    message_text TEXT,
    sent_at TEXT,
    edited_at TEXT,
    message_link TEXT,
    fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (channel_id, telegram_message_id)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL REFERENCES channels(id),
    event_type TEXT NOT NULL
        CHECK (event_type IN ('form', 'deadline', 'ppt', 'oa', 'interview', 'meeting',
                               'document_submission', 'reschedule', 'other')),
    title TEXT NOT NULL,
    description TEXT,
    event_datetime TEXT,
    status TEXT NOT NULL DEFAULT 'pending_review'
        CHECK (status IN ('pending_review', 'confirmed', 'cancelled')),
    source_message_id INTEGER REFERENCES messages(id),
    calendar_event_id TEXT,
    calendar_synced_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    """Adds any missing columns to an already-existing table (additive migration)."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl_type in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl_type}")


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _ensure_columns(
        conn,
        "channels",
        {"last_extracted_message_id": "INTEGER", "discovered_from_message_id": "INTEGER"},
    )
    conn.commit()


def upsert_channel(
    conn: sqlite3.Connection,
    telegram_id: int,
    name: str,
    username: str | None = None,
    channel_type: str = "discovery",
    status: str = "active",
    discovered_from_message_id: int | None = None,
) -> None:
    """Inserts a channel, or refreshes name/username if it's already registered.
    Status and discovered_from_message_id are only set on first insert so a
    discovery re-scan can't downgrade an already-approved channel."""
    conn.execute(
        """
        INSERT INTO channels (telegram_id, name, username, channel_type, status, discovered_from_message_id)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(telegram_id) DO UPDATE SET
            name = excluded.name,
            username = excluded.username
        """,
        (telegram_id, name, username, channel_type, status, discovered_from_message_id),
    )
    conn.commit()


def set_channel_status(conn: sqlite3.Connection, telegram_id: int, status: str) -> None:
    conn.execute(
        "UPDATE channels SET status = ? WHERE telegram_id = ?",
        (status, telegram_id),
    )
    conn.commit()


def get_channel_by_telegram_id(conn: sqlite3.Connection, telegram_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM channels WHERE telegram_id = ?", (telegram_id,)
    ).fetchone()


def list_channels(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM channels ORDER BY channel_type, name").fetchall()


def insert_message(
    conn: sqlite3.Connection,
    channel_id: int,
    channel_telegram_id: int,
    channel_name: str,
    telegram_message_id: int,
    message_text: str | None,
    sent_at: str | None,
    edited_at: str | None,
    message_link: str | None,
) -> None:
    """Insert a message, or update text/edit time if it already exists (edits)."""
    conn.execute(
        """
        INSERT INTO messages (
            channel_id, channel_telegram_id, channel_name, telegram_message_id,
            message_text, sent_at, edited_at, message_link
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(channel_id, telegram_message_id) DO UPDATE SET
            message_text = excluded.message_text,
            edited_at = excluded.edited_at
        """,
        (
            channel_id,
            channel_telegram_id,
            channel_name,
            telegram_message_id,
            message_text,
            sent_at,
            edited_at,
            message_link,
        ),
    )
    conn.commit()


def get_last_synced_message_id(conn: sqlite3.Connection, telegram_id: int) -> int | None:
    row = conn.execute(
        "SELECT last_synced_message_id FROM channels WHERE telegram_id = ?", (telegram_id,)
    ).fetchone()
    return row["last_synced_message_id"] if row else None


def update_last_synced_message_id(conn: sqlite3.Connection, telegram_id: int, message_id: int) -> None:
    conn.execute(
        "UPDATE channels SET last_synced_message_id = ? WHERE telegram_id = ?",
        (message_id, telegram_id),
    )
    conn.commit()


def get_messages_after(conn: sqlite3.Connection, channel_id: int, after_message_id: int = 0) -> list[sqlite3.Row]:
    """Messages for a channel with telegram_message_id greater than the given cursor,
    in chronological order. Used by both discovery-scan and extraction cursors."""
    return conn.execute(
        "SELECT * FROM messages WHERE channel_id = ? AND telegram_message_id > ? ORDER BY telegram_message_id",
        (channel_id, after_message_id),
    ).fetchall()


def get_recent_messages(conn: sqlite3.Connection, channel_id: int, before_message_id: int, limit: int) -> list[sqlite3.Row]:
    """Most recent `limit` messages strictly before a cursor, oldest first. Used to give
    the extraction step trailing context for events split across consecutive messages."""
    rows = conn.execute(
        """
        SELECT * FROM messages
        WHERE channel_id = ? AND telegram_message_id <= ?
        ORDER BY telegram_message_id DESC
        LIMIT ?
        """,
        (channel_id, before_message_id, limit),
    ).fetchall()
    return list(reversed(rows))


def update_last_extracted_message_id(conn: sqlite3.Connection, telegram_id: int, message_id: int) -> None:
    conn.execute(
        "UPDATE channels SET last_extracted_message_id = ? WHERE telegram_id = ?",
        (message_id, telegram_id),
    )
    conn.commit()


def list_open_events(conn: sqlite3.Connection, channel_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM events WHERE channel_id = ? AND status != 'cancelled' ORDER BY id",
        (channel_id,),
    ).fetchall()


def insert_event(
    conn: sqlite3.Connection,
    channel_id: int,
    event_type: str,
    title: str,
    description: str | None,
    event_datetime: str | None,
    source_message_id: int | None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO events (channel_id, event_type, title, description, event_datetime, source_message_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (channel_id, event_type, title, description, event_datetime, source_message_id),
    )
    conn.commit()
    return cur.lastrowid


def update_event(
    conn: sqlite3.Connection,
    event_id: int,
    event_type: str,
    title: str,
    description: str | None,
    event_datetime: str | None,
    source_message_id: int | None,
) -> None:
    """Applies an AI-detected update (e.g. reschedule) to an existing event.
    Resets status to 'pending_review' so a changed event always needs a fresh
    human confirmation before it's (re-)synced to Calendar."""
    conn.execute(
        """
        UPDATE events SET
            event_type = ?, title = ?, description = ?, event_datetime = ?,
            source_message_id = ?, status = 'pending_review', updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (event_type, title, description, event_datetime, source_message_id, event_id),
    )
    conn.commit()


def list_events(conn: sqlite3.Connection, statuses: set[str] | None = None) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT events.*, channels.name AS channel_name
        FROM events JOIN channels ON channels.id = events.channel_id
        ORDER BY events.event_datetime IS NULL, events.event_datetime, events.id
        """
    ).fetchall()
    if statuses:
        rows = [r for r in rows if r["status"] in statuses]
    return rows


def set_event_status(conn: sqlite3.Connection, event_id: int, status: str) -> None:
    conn.execute(
        "UPDATE events SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (status, event_id),
    )
    conn.commit()


def list_events_to_sync(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Confirmed events that are unsynced or changed since their last sync."""
    return conn.execute(
        """
        SELECT * FROM events
        WHERE status = 'confirmed'
          AND (calendar_event_id IS NULL OR calendar_synced_at IS NULL OR updated_at > calendar_synced_at)
        """
    ).fetchall()


def mark_event_synced(conn: sqlite3.Connection, event_id: int, calendar_event_id: str) -> None:
    conn.execute(
        "UPDATE events SET calendar_event_id = ?, calendar_synced_at = CURRENT_TIMESTAMP WHERE id = ?",
        (calendar_event_id, event_id),
    )
    conn.commit()
