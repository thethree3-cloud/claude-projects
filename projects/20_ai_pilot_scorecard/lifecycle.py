"""Every change to a pilot goes through here, so the order can't be skipped.

    idea -> submitted -> Gate 1 -> approved -> baseline_set -> pilot_running -> results_in -> Gate 2
                          |-> rejected                                          scale  -> scaled -> handed_off
                          '-> needs_info -> submitted                           change -> pilot_running (next round)
                                                                                stop   -> stopped

The rules that keep a pilot honest:
- Metrics are fixed before the baseline is set; baseline numbers can't be added
  once the pilot starts, so "before" can't be rewritten after the fact.
- Pilot numbers are only accepted while a round is running.
- Rejecting, stopping and overruling the recommendation all need a reason.
- "Handed off" needs the full checklist: owner, support contact, user guide,
  security brief, training.
Every move is written to the events table.
"""

import csv

import db
import scorecard

STATUSES = ("idea", "submitted", "needs_info", "rejected", "approved", "baseline_set",
            "pilot_running", "results_in", "scaled", "stopped", "handed_off")
SENSITIVITY = ("public", "internal", "confidential", "restricted")
REQUIRED_TO_SUBMIT = ("title", "team", "problem", "current_process", "data_sensitivity")
EDITABLE_METRICS = ("idea", "submitted", "needs_info", "approved")
GATE2_DECISIONS = ("scale", "change", "stop", "measure_more")


class StepError(ValueError):
    """A step that isn't allowed right now, with the reason in plain words."""


def _require(cond, message):
    if not cond:
        raise StepError(message)


def _move(conn, pilot_id, to_status, actor=None, reason=None, round_=None):
    p = db.pilot(conn, pilot_id)
    conn.execute("UPDATE pilots SET status = ?, round = COALESCE(?, round) WHERE id = ?",
                 (to_status, round_, pilot_id))
    conn.execute("INSERT INTO events (pilot_id, at, actor, from_status, to_status, reason) VALUES (?, ?, ?, ?, ?, ?)",
                 (pilot_id, db.now(), actor, p["status"], to_status, reason))


def _status(conn, pilot_id, *allowed):
    s = db.pilot(conn, pilot_id)["status"]
    _require(s in allowed, f"pilot {pilot_id} is '{s}'; this step needs {' or '.join(repr(a) for a in allowed)}")
    return s


# --- Intake -------------------------------------------------------------------------

def add_pilot(conn, title, actor=None, **fields):
    _require(title and title.strip(), "a pilot needs a title")
    allowed = {"team", "submitter", "problem", "current_process", "approach", "tool",
               "data_sensitivity", "volume_per_week"}
    unknown = set(fields) - allowed
    _require(not unknown, f"unknown field(s): {', '.join(sorted(unknown))}")
    _check_fields(fields)
    cols = ["title", "created_at", *fields]
    cur = conn.execute(f"INSERT INTO pilots ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       [title.strip(), db.now(), *fields.values()])
    conn.execute("INSERT INTO events (pilot_id, at, actor, from_status, to_status, reason) VALUES (?, ?, ?, NULL, 'idea', NULL)",
                 (cur.lastrowid, db.now(), actor))
    conn.commit()
    return cur.lastrowid


def _check_fields(fields):
    if fields.get("data_sensitivity") is not None:
        _require(fields["data_sensitivity"] in SENSITIVITY,
                 f"data_sensitivity must be one of: {', '.join(SENSITIVITY)}")
    if fields.get("volume_per_week") is not None:
        _require(float(fields["volume_per_week"]) >= 0, "volume_per_week can't be negative")


def update_pilot(conn, pilot_id, **fields):
    """Change intake fields. Only before Gate 1 approves it, or the volume until the pilot starts."""
    status = db.pilot(conn, pilot_id)["status"]
    if set(fields) == {"volume_per_week"}:
        _require(status in EDITABLE_METRICS, f"volume is fixed once the baseline is set (pilot is '{status}')")
    else:
        _require(status in ("idea", "submitted", "needs_info"), f"intake is closed once Gate 1 approves (pilot is '{status}')")
    _check_fields(fields)
    for key, value in fields.items():
        _require(key in ("title", "team", "submitter", "problem", "current_process", "approach", "tool",
                         "data_sensitivity", "volume_per_week"), f"unknown field {key!r}")
        conn.execute(f"UPDATE pilots SET {key} = ? WHERE id = ?", (value, pilot_id))
    conn.commit()


def submit(conn, pilot_id, actor=None):
    _status(conn, pilot_id, "idea", "needs_info")
    p = db.pilot(conn, pilot_id)
    missing = [f for f in REQUIRED_TO_SUBMIT if not p.get(f)]
    _require(not missing, f"fill in before submitting: {', '.join(missing)}")
    _move(conn, pilot_id, "submitted", actor)
    conn.commit()


def gate1(conn, pilot_id, decision, decided_by, reason=None):
    _status(conn, pilot_id, "submitted")
    _require(decision in ("approve", "reject", "needs_info"), "Gate 1 decision is approve, reject or needs_info")
    _require(decided_by, "Gate 1 needs the name of who decided")
    if decision != "approve":
        _require(reason and reason.strip(), f"'{decision}' needs a reason")
    conn.execute("INSERT INTO decisions (pilot_id, gate, round, decision, decided_by, reason, decided_at) "
                 "VALUES (?, 'gate1', ?, ?, ?, ?, ?)",
                 (pilot_id, db.pilot(conn, pilot_id)["round"], decision, decided_by, reason, db.now()))
    _move(conn, pilot_id, {"approve": "approved", "reject": "rejected", "needs_info": "needs_info"}[decision],
          decided_by, reason)
    conn.commit()


# --- Metrics and numbers ------------------------------------------------------------

def add_metric(conn, pilot_id, name, unit, kind, direction):
    _status(conn, pilot_id, *EDITABLE_METRICS)
    _require(kind in ("primary", "guardrail"), "kind is primary or guardrail")
    _require(direction in ("lower", "higher"), "direction is lower (lower is better) or higher")
    _require(name and unit, "a metric needs a name and a unit")
    if kind == "primary":
        _require(not any(m["kind"] == "primary" for m in db.metrics(conn, pilot_id)),
                 "a pilot has one primary metric")
    cur = conn.execute("INSERT INTO metrics (pilot_id, name, unit, kind, direction) VALUES (?, ?, ?, ?, ?)",
                       (pilot_id, name, unit, kind, direction))
    conn.commit()
    return cur.lastrowid


def _insert_measurement(conn, pilot_id, metric_name, phase, value, measured_on=None, source=None, note=None):
    p = db.pilot(conn, pilot_id)
    met = db.metric_by_name(conn, pilot_id, metric_name)
    _require(phase in ("baseline", "pilot"), "phase is baseline or pilot")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise StepError(f"{value!r} isn't a number") from None
    _require(number == number and number not in (float("inf"), float("-inf")), f"{value!r} isn't a usable number")
    if phase == "baseline":
        _require(p["status"] in ("approved",),
                 f"baseline numbers are taken after Gate 1 approves and before the baseline is set (pilot is '{p['status']}')")
        round_ = 0
    else:
        _require(p["status"] == "pilot_running", f"pilot numbers are taken while a round is running (pilot is '{p['status']}')")
        round_ = p["round"]
    conn.execute("INSERT INTO measurements (metric_id, phase, round, value, measured_on, source, note) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?)", (met["id"], phase, round_, number, measured_on, source, note))


def add_measurement(conn, pilot_id, metric_name, phase, value, **extra):
    _insert_measurement(conn, pilot_id, metric_name, phase, value, **extra)
    conn.commit()


CSV_COLUMNS = ("metric", "phase", "value")


def import_csv(conn, pilot_id, path):
    """Add measurements from a CSV (metric, phase, value, optional measured_on, source, note).

    All or nothing: one bad row and no rows are added, with every problem listed."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        header = [h.strip().lower() for h in (reader.fieldnames or [])]
        missing = [c for c in CSV_COLUMNS if c not in header]
        _require(not missing, f"CSV is missing column(s): {', '.join(missing)}")
        rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in reader]
    problems = []
    try:
        for i, r in enumerate(rows, start=2):  # row 1 is the header
            try:
                _insert_measurement(conn, pilot_id, r["metric"], r["phase"].lower(), r["value"],
                                    measured_on=r.get("measured_on") or None, source=r.get("source") or None,
                                    note=r.get("note") or None)
            except (StepError, LookupError) as e:
                problems.append(f"row {i}: {e}")
        if problems:
            raise StepError("nothing imported:\n  " + "\n  ".join(problems))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return len(rows)


def add_cost(conn, pilot_id, category, amount, unit, recurrence, note=None):
    db.pilot(conn, pilot_id)
    _require(category in ("license", "api", "build", "training", "other"),
             "category is license, api, build, training or other")
    _require(unit in ("usd", "hours"), "unit is usd or hours")
    _require(recurrence in ("one_time", "per_year"), "recurrence is one_time or per_year")
    _require(float(amount) >= 0, "a cost can't be negative")
    conn.execute("INSERT INTO costs (pilot_id, category, amount, unit, recurrence, note) VALUES (?, ?, ?, ?, ?, ?)",
                 (pilot_id, category, float(amount), unit, recurrence, note))
    conn.commit()


# --- Running the pilot --------------------------------------------------------------

def set_baseline(conn, pilot_id, actor=None):
    _status(conn, pilot_id, "approved")
    p, mets = db.pilot(conn, pilot_id), db.metrics(conn, pilot_id)
    _require(any(m["kind"] == "primary" for m in mets), "add a primary metric first")
    _require(any(m["kind"] == "guardrail" for m in mets), "add at least one guardrail metric (errors, rework, corrections)")
    empty = [m["name"] for m in mets if not db.values(conn, m["id"], "baseline")]
    _require(not empty, f"no baseline numbers yet for: {', '.join(empty)}")
    _require(p["volume_per_week"] is not None, "set how often the task happens (volume per week) first")
    _move(conn, pilot_id, "baseline_set", actor)
    conn.commit()


def start(conn, pilot_id, actor=None):
    _status(conn, pilot_id, "baseline_set")
    _move(conn, pilot_id, "pilot_running", actor)
    conn.commit()


def results_in(conn, pilot_id, actor=None):
    _status(conn, pilot_id, "pilot_running")
    p = db.pilot(conn, pilot_id)
    empty = [m["name"] for m in db.metrics(conn, pilot_id) if not db.values(conn, m["id"], "pilot", p["round"])]
    _require(not empty, f"no pilot numbers this round for: {', '.join(empty)}")
    _move(conn, pilot_id, "results_in", actor)
    conn.commit()


def gate2(conn, pilot_id, decision, decided_by, reason=None):
    """Record the Gate 2 decision next to what the rules recommended."""
    _status(conn, pilot_id, "results_in")
    _require(decision in GATE2_DECISIONS, f"Gate 2 decision is one of: {', '.join(GATE2_DECISIONS)}")
    _require(decided_by, "Gate 2 needs the name of who decided")
    card = scorecard.build(conn, pilot_id)
    rec = card["recommendation"]
    overruled = decision != rec["outcome"]
    if overruled:
        _require(reason and reason.strip(),
                 f"the rules recommend '{rec['outcome']}' ({rec['rule']}); overruling needs a reason")
    if decision == "stop":
        _require(reason and reason.strip(), "stopping needs a reason: what was learned")
    conn.execute("INSERT INTO decisions (pilot_id, gate, round, recommendation, rule, decision, decided_by, reason, "
                 "overruled, decided_at) VALUES (?, 'gate2', ?, ?, ?, ?, ?, ?, ?, ?)",
                 (pilot_id, card["round"], rec["outcome"], f"{rec['rule']}: {rec['because']}", decision,
                  decided_by, reason, int(overruled), db.now()))
    if decision == "scale":
        _move(conn, pilot_id, "scaled", decided_by, reason)
    elif decision == "stop":
        _move(conn, pilot_id, "stopped", decided_by, reason)
    elif decision == "change":
        _move(conn, pilot_id, "pilot_running", decided_by, reason, round_=card["round"] + 1)
    else:  # measure_more: same round, keep collecting
        _move(conn, pilot_id, "pilot_running", decided_by, reason)
    conn.commit()
    return rec, overruled


# --- Handoff ------------------------------------------------------------------------

HANDOFF_ITEMS = ("owner", "support_contact", "user_guide", "security_brief", "training_done")


def update_handoff(conn, pilot_id, **items):
    _status(conn, pilot_id, "scaled")
    unknown = set(items) - set(HANDOFF_ITEMS)
    _require(not unknown, f"unknown checklist item(s): {', '.join(sorted(unknown))}")
    conn.execute("INSERT OR IGNORE INTO handoff (pilot_id) VALUES (?)", (pilot_id,))
    for key, value in items.items():
        conn.execute(f"UPDATE handoff SET {key} = ? WHERE pilot_id = ?",
                     (int(bool(value)) if key not in ("owner", "support_contact") else value, pilot_id))
    conn.commit()


def missing_handoff(conn, pilot_id):
    h = db.handoff(conn, pilot_id) or {}
    return [k for k in HANDOFF_ITEMS if not h.get(k)]


def hand_off(conn, pilot_id, actor=None):
    _status(conn, pilot_id, "scaled")
    missing = missing_handoff(conn, pilot_id)
    _require(not missing, f"handoff checklist not done: {', '.join(missing)}")
    _move(conn, pilot_id, "handed_off", actor)
    conn.commit()
