import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    title TEXT NOT NULL,
    budget INTEGER NOT NULL,
    items TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'skipped'))
);
CREATE INDEX IF NOT EXISTS plans_day ON plans(day);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    plan_id TEXT UNIQUE REFERENCES plans(id),
    day TEXT NOT NULL,
    title TEXT NOT NULL,
    items TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_session ON sessions((1)) WHERE finished_at IS NULL;
CREATE INDEX IF NOT EXISTS sessions_day ON sessions(day);
CREATE TABLE IF NOT EXISTS sets (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    slot TEXT NOT NULL,
    exercise_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    load REAL,
    band TEXT,
    warmup INTEGER NOT NULL CHECK (warmup IN (0, 1)),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sets_session ON sets(session_id);
CREATE TABLE IF NOT EXISTS weigh_ins (
    day TEXT PRIMARY KEY,
    kg REAL NOT NULL CHECK (kg > 0)
);
CREATE TABLE IF NOT EXISTS notes (
    exercise_id TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
PRAGMA user_version = 1;
"""

PUBLIC_ACCESS_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS public_sessions (
    token_hash TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS public_login_attempts (
    client TEXT PRIMARY KEY,
    attempts TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS public_login_attempts_expiry ON public_login_attempts(expires_at);
PRAGMA user_version = 2;
COMMIT;
"""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize(path):
    db = connect(path)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            db.executescript(SCHEMA)
        if version < 2:
            db.executescript(PUBLIC_ACCESS_SCHEMA)
    finally:
        db.close()


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def write():
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except BaseException:
        db.rollback()
        raise
    else:
        db.commit()


def setting(db, name, default=None):
    row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return default if row is None else json.loads(row["value"])


def set_setting(db, name, value):
    db.execute(
        "INSERT INTO settings VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
        (name, json.dumps(value, separators=(",", ":"))),
    )


def as_record(row):
    result = dict(row)
    if "items" in result:
        result["items"] = json.loads(result["items"])
    return result


def workspace(db):
    plans = [as_record(row) for row in db.execute("SELECT * FROM plans ORDER BY day, id")]
    sessions = {}
    for row in db.execute("SELECT * FROM sessions ORDER BY day DESC, started_at DESC, id"):
        sessions[row["id"]] = {**as_record(row), "sets": []}
    for row in db.execute("SELECT * FROM sets ORDER BY created_at, id"):
        sessions[row["session_id"]]["sets"].append(as_record(row))
    return {
        "preferences": setting(db, "preferences"),
        "horizon": setting(db, "horizon"),
        "plans": plans,
        "sessions": list(sessions.values()),
        "weigh_ins": [dict(row) for row in db.execute("SELECT * FROM weigh_ins ORDER BY day")],
        "notes": dict(db.execute("SELECT exercise_id, value FROM notes").fetchall()),
    }
