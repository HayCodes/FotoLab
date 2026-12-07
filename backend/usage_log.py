"""Anonymous usage records used to tune the photo engine's defaults.

No photos, faces, IP addresses or file names are stored: only the settings
someone chose, what the engine measured, which warnings appeared, what they did
next (adjusted, downloaded) and an optional thumbs up/down. A session is a
one-way hash of the temporary upload id, so records cannot be traced back to a
person. Logging never breaks a request: failures are ignored.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from hashlib import sha256
from pathlib import Path
from threading import Lock

DATA_DIR = Path(os.environ.get("PASSPORT_DATA_DIR", Path(__file__).parent / "data"))
DB_PATH = DATA_DIR / "usage.sqlite3"
ENABLED = os.environ.get("PASSPORT_USAGE_LOG", "on") != "off"

# Settings worth learning from; anything else in a request is ignored.
SETTINGS = ("preset", "background", "natural_retouch", "framing_style", "straighten",
            "shoulder_balance", "refine_framing", "zoom", "offset_x", "offset_y")

_lock = Lock()
_conn: sqlite3.Connection | None = None


def _db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY,
            ts REAL NOT NULL,
            session TEXT NOT NULL,
            kind TEXT NOT NULL,          -- preview | download | failed | feedback
            export TEXT,
            settings TEXT NOT NULL,      -- JSON of SETTINGS
            measures TEXT,               -- JSON: head_ratio, eye_from_bottom, source_dpi, ...
            warnings TEXT,               -- JSON list of warning codes
            rating INTEGER,              -- 1 thumbs up, -1 thumbs down
            ms INTEGER                   -- server processing time
        )""")
        _conn.execute("CREATE INDEX IF NOT EXISTS events_session ON events(session)")
        _conn.commit()
    return _conn


def session_of(upload_id: str | None) -> str:
    return sha256((upload_id or "direct").encode()).hexdigest()[:16]


def _settings(options: dict) -> str:
    return json.dumps({k: options[k] for k in SETTINGS if k in options}, sort_keys=True)


def _measures(report: dict) -> dict:
    framing = report.get("framing") or {}
    out = {k: framing.get(k) for k in ("head_ratio", "eye_from_bottom", "head_ok", "eyes_ok") if k in framing}
    for k in ("source_dpi", "shoulders", "face_count"):
        if k in report:
            out[k] = report[k]
    pose = report.get("pose") or {}
    for k in ("roll", "yaw", "pitch"):
        if pose.get(k) is not None:
            out[k] = pose[k]
    return out


def record(kind: str, upload_id: str | None, options: dict, *, export: str | None = None,
           report: dict | None = None, rating: int | None = None, ms: int | None = None) -> None:
    if not ENABLED:
        return
    try:
        warnings = [w.get("code") for w in (report or {}).get("warnings", []) if isinstance(w, dict)]
        with _lock:
            db = _db()
            db.execute(
                "INSERT INTO events (ts, session, kind, export, settings, measures, warnings, rating, ms)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (time.time(), session_of(upload_id), kind, export, _settings(options),
                 json.dumps(_measures(report or {})), json.dumps(warnings), rating, ms))
            db.commit()
    except Exception:
        pass


def events() -> list[dict]:
    """All records, oldest first, with JSON fields decoded (for the insights script)."""
    with _lock:
        rows = _db().execute(
            "SELECT ts, session, kind, export, settings, measures, warnings, rating, ms FROM events ORDER BY id"
        ).fetchall()
    keys = ("ts", "session", "kind", "export", "settings", "measures", "warnings", "rating", "ms")
    out = []
    for row in rows:
        item = dict(zip(keys, row))
        for k in ("settings", "measures", "warnings"):
            item[k] = json.loads(item[k] or "null")
        out.append(item)
    return out
