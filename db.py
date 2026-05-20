"""SQLite schema and helpers for the HTW room finder."""
from __future__ import annotations

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "htw.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    rgid              INTEGER PRIMARY KEY,
    name              TEXT NOT NULL,
    building          TEXT,
    room_type         TEXT,
    zusatzbezeichnung TEXT,
    scraped_at        TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    rgid            INTEGER NOT NULL REFERENCES rooms(rgid),
    publishid       TEXT,
    title           TEXT NOT NULL,
    group_label     TEXT,
    weekday         INTEGER NOT NULL,
    start_time      TEXT NOT NULL,
    end_time        TEXT NOT NULL,
    recurrence      TEXT NOT NULL,
    date_from       TEXT,
    date_to         TEXT,
    excluded_dates  TEXT,
    lecturer        TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_rgid ON events(rgid);
CREATE INDEX IF NOT EXISTS idx_events_weekday ON events(weekday);
"""

WEEKDAY_DE = {
    "Montag": 1,
    "Dienstag": 2,
    "Mittwoch": 3,
    "Donnerstag": 4,
    "Freitag": 5,
    "Samstag": 6,
    "Sonntag": 7,
}


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    conn.execute("PRAGMA foreign_keys = ON")
    # Idempotent migration for DBs created before zusatzbezeichnung existed.
    try:
        conn.execute("ALTER TABLE rooms ADD COLUMN zusatzbezeichnung TEXT")
    except sqlite3.OperationalError:
        pass
    return conn


def update_room_zusatzbezeichnung(conn: sqlite3.Connection, rgid: int,
                                  zusatz: str | None) -> int:
    """Update zusatzbezeichnung for an existing room. Returns rows changed."""
    cur = conn.execute(
        "UPDATE rooms SET zusatzbezeichnung = ? WHERE rgid = ?",
        (zusatz, rgid),
    )
    return cur.rowcount


def upsert_room(conn: sqlite3.Connection, rgid: int, name: str,
                building: str | None, room_type: str | None,
                scraped_at: str) -> None:
    conn.execute(
        """INSERT INTO rooms (rgid, name, building, room_type, scraped_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(rgid) DO UPDATE SET
             name=excluded.name,
             building=excluded.building,
             room_type=excluded.room_type,
             scraped_at=excluded.scraped_at""",
        (rgid, name, building, room_type, scraped_at),
    )


def replace_events(conn: sqlite3.Connection, rgid: int,
                   events: list[dict]) -> None:
    """Delete existing events for a room and insert the fresh batch."""
    conn.execute("DELETE FROM events WHERE rgid = ?", (rgid,))
    conn.executemany(
        """INSERT INTO events
             (rgid, publishid, title, group_label, weekday, start_time, end_time,
              recurrence, date_from, date_to, excluded_dates, lecturer)
           VALUES (:rgid, :publishid, :title, :group_label, :weekday, :start_time,
                   :end_time, :recurrence, :date_from, :date_to, :excluded_dates,
                   :lecturer)""",
        events,
    )
