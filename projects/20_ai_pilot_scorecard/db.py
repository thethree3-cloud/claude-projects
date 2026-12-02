"""SQLite storage for the AI Pilot Scorecard.

One file holds everything. Every table is created here, and settings get their
defaults on first open, so `connect()` is all a caller needs.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "scorecard.db"

# Starting values decided 2026-11-30 (SPEC.md, "Decisions"). All are settings a
# person can change; reports always show the values that were used.
DEFAULT_SETTINGS = {
    "hourly_rate": 50.0,          # loaded cost of one hour of work, in dollars (fictional default)
    "min_samples": 5,             # per phase, before any recommendation
    "improvement_target": 0.30,   # primary metric must improve by at least 30%
    "guardrail_limit": 0.10,      # a guardrail may get worse by at most 10%
    "working_weeks": 48,          # per year
    "hours_per_day": 8,           # for metrics measured in days
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS pilots (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    team TEXT,
    submitter TEXT,
    problem TEXT,
    current_process TEXT,
    approach TEXT,
    tool TEXT,
    data_sensitivity TEXT CHECK (data_sensitivity IN ('public', 'internal', 'confidential', 'restricted')),
    volume_per_week REAL CHECK (volume_per_week IS NULL OR volume_per_week >= 0),
    status TEXT NOT NULL DEFAULT 'idea',
    round INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY,
    pilot_id INTEGER NOT NULL REFERENCES pilots(id),
    name TEXT NOT NULL,
    unit TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('primary', 'guardrail')),
    direction TEXT NOT NULL CHECK (direction IN ('lower', 'higher')),
    UNIQUE (pilot_id, name)
);
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY,
    metric_id INTEGER NOT NULL REFERENCES metrics(id),
    phase TEXT NOT NULL CHECK (phase IN ('baseline', 'pilot')),
    round INTEGER NOT NULL,          -- 0 for baseline, the pilot round otherwise
    value REAL NOT NULL,
    measured_on TEXT,
    source TEXT,
    note TEXT
);
CREATE TABLE IF NOT EXISTS costs (
    id INTEGER PRIMARY KEY,
    pilot_id INTEGER NOT NULL REFERENCES pilots(id),
    category TEXT NOT NULL CHECK (category IN ('license', 'api', 'build', 'training', 'other')),
    amount REAL NOT NULL CHECK (amount >= 0),
    unit TEXT NOT NULL CHECK (unit IN ('usd', 'hours')),
    recurrence TEXT NOT NULL CHECK (recurrence IN ('one_time', 'per_year')),
    note TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY,
    pilot_id INTEGER NOT NULL REFERENCES pilots(id),
    gate TEXT NOT NULL CHECK (gate IN ('gate1', 'gate2')),
    round INTEGER NOT NULL,
    recommendation TEXT,             -- gate2 only: what the rules said
    rule TEXT,                       -- gate2 only: the rule that fired, in plain words
    decision TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    reason TEXT,
    overruled INTEGER NOT NULL DEFAULT 0,
    decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoff (
    pilot_id INTEGER PRIMARY KEY REFERENCES pilots(id),
    owner TEXT,
    support_contact TEXT,
    user_guide INTEGER NOT NULL DEFAULT 0,
    security_brief INTEGER NOT NULL DEFAULT 0,
    training_done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    pilot_id INTEGER NOT NULL REFERENCES pilots(id),
    at TEXT NOT NULL,
    actor TEXT,
    from_status TEXT,
    to_status TEXT NOT NULL,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS writeups (
    id INTEGER PRIMARY KEY,
    pilot_id INTEGER NOT NULL REFERENCES pilots(id),
    round INTEGER NOT NULL,
    status TEXT NOT NULL,            -- the pilot's status it was written for
    created_at TEXT NOT NULL,
    model TEXT,
    content TEXT NOT NULL,           -- JSON, already checked by validate.writeup
    removed TEXT NOT NULL            -- JSON list of what the checker took out
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=DEFAULT_PATH):
    """Open (and if needed create) the database. Use ':memory:' in tests."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
    return conn


def get_settings(conn):
    out = {}
    for row in conn.execute("SELECT key, value FROM settings"):
        default = DEFAULT_SETTINGS.get(row["key"])
        out[row["key"]] = type(default)(float(row["value"])) if default is not None else row["value"]
    return out


def set_setting(conn, key, value):
    if key not in DEFAULT_SETTINGS:
        raise ValueError(f"unknown setting {key!r}; known: {', '.join(DEFAULT_SETTINGS)}")
    number = float(value)
    if number < 0 or (key in ("min_samples", "working_weeks", "hours_per_day") and number < 1):
        raise ValueError(f"{key} must be positive")
    if key in ("improvement_target", "guardrail_limit") and number > 1:
        raise ValueError(f"{key} is a fraction: 0.3 means 30%")
    conn.execute("UPDATE settings SET value = ? WHERE key = ?", (str(value), key))
    conn.commit()


def pilot(conn, pilot_id):
    row = conn.execute("SELECT * FROM pilots WHERE id = ?", (pilot_id,)).fetchone()
    if row is None:
        raise LookupError(f"no pilot with id {pilot_id}")
    return dict(row)


def metrics(conn, pilot_id):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM metrics WHERE pilot_id = ? ORDER BY kind DESC, id", (pilot_id,))]


def metric_by_name(conn, pilot_id, name):
    row = conn.execute("SELECT * FROM metrics WHERE pilot_id = ? AND name = ?", (pilot_id, name)).fetchone()
    if row is None:
        raise LookupError(f"pilot {pilot_id} has no metric named {name!r}")
    return dict(row)


def values(conn, metric_id, phase, round_=None):
    sql = "SELECT value FROM measurements WHERE metric_id = ? AND phase = ?"
    args = [metric_id, phase]
    if round_ is not None:
        sql += " AND round = ?"
        args.append(round_)
    return [r["value"] for r in conn.execute(sql + " ORDER BY id", args)]


def costs(conn, pilot_id):
    return [dict(r) for r in conn.execute("SELECT * FROM costs WHERE pilot_id = ? ORDER BY id", (pilot_id,))]


def handoff(conn, pilot_id):
    row = conn.execute("SELECT * FROM handoff WHERE pilot_id = ?", (pilot_id,)).fetchone()
    return dict(row) if row else None


def events(conn, pilot_id):
    return [dict(r) for r in conn.execute("SELECT * FROM events WHERE pilot_id = ? ORDER BY id", (pilot_id,))]


def decisions(conn, pilot_id=None):
    if pilot_id is None:
        return [dict(r) for r in conn.execute("SELECT * FROM decisions ORDER BY id")]
    return [dict(r) for r in conn.execute("SELECT * FROM decisions WHERE pilot_id = ? ORDER BY id", (pilot_id,))]
