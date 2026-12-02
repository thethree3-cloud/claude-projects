"""Shared helpers for the Streamlit app (Slice 4).

The app is a thin layer: every change still goes through lifecycle.py, every
number comes from scorecard.build(), and every Claude answer goes through
validate.py. Nothing here does math or makes a decision.
"""

import os
import tempfile
from pathlib import Path

import streamlit as st

import db
import demo
import lifecycle as lc

DB_ENV = "PILOT_SCORECARD_DB"
DEMO_ENV = "PILOT_SCORECARD_DEMO"          # "1" in the public deployment (Dockerfile)
RESULTS_URL = ("https://github.com/thethree3-cloud/claude-projects/blob/main/"
               "projects/20_ai_pilot_scorecard/evals/RESULTS.md")
CLAUDE_OFF = ("Turned off in the public demo: there's no API key in the cloud, so no one can run up a bill. "
              f"Measured results of the Claude features: [evals/RESULTS.md]({RESULTS_URL}).")
DEFAULT_DB = db.DEFAULT_PATH.parent / "demo.db"

STATUS_WORDS = {"idea": "Idea", "submitted": "At Gate 1", "needs_info": "Needs info", "rejected": "Rejected",
                "approved": "Approved", "baseline_set": "Baseline set", "pilot_running": "Pilot running",
                "results_in": "At Gate 2", "scaled": "Scaled", "stopped": "Stopped", "handed_off": "Handed off"}
STATUS_COLOR = {"rejected": "red", "stopped": "red", "scaled": "green", "handed_off": "green",
                "results_in": "orange", "needs_info": "orange"}
OUTCOME = {"scale": ("Scale", "green"), "change": ("Change", "orange"), "stop": ("Stop", "red"),
           "measure_more": ("Measure more", "blue")}


def demo_mode():
    """The public deployment: a private demo copy per visitor, Claude features off."""
    return os.environ.get(DEMO_ENV) == "1"


def db_path():
    """The database file. Public demo: this visitor's own fresh copy of the demo company.
    Otherwise $PILOT_SCORECARD_DB, else the demo database (built on first run)."""
    if demo_mode():
        path = st.session_state.get("demo_db")
        if not path or not Path(path).exists():
            path = str(demo.build(Path(tempfile.mkdtemp(prefix="pilot-demo-")) / "demo.db"))
            st.session_state["demo_db"] = path
        return Path(path)
    path = Path(os.environ.get(DB_ENV) or DEFAULT_DB)
    if not path.exists() and path == DEFAULT_DB:
        demo.build(path)
    return path


def conn():
    """A fresh connection per rerun: sqlite connections can't be shared across Streamlit's threads."""
    return db.connect(db_path())


def status_badge(status):
    st.badge(STATUS_WORDS.get(status, status), color=STATUS_COLOR.get(status, "blue"))


def money(x):
    return "n/a" if x is None else f"${x:,.0f}"


def run_step(fn, *args, success=None, **kwargs):
    """Run one lifecycle step. A refused step shows why; a done step shows a toast and reruns."""
    try:
        result = fn(*args, **kwargs)
    except (lc.StepError, LookupError, ValueError) as e:
        st.error(str(e), icon=":material/block:")
        return None
    if success:
        st.session_state["flash"] = success
    st.rerun()
    return result


def show_flash():
    """A message from the step that just ran, shown once after the rerun."""
    message = st.session_state.pop("flash", None)
    if message:
        st.toast(message, icon=":material/check_circle:")


def _remember_pilot(widget_key):
    st.session_state["pilot_id"] = st.session_state[widget_key]


def pick_pilot(c, where, label="Pilot"):
    """A pilot selector that remembers the choice across pages.

    The choice lives in plain session state ("pilot_id"); each page's selectbox
    has its own key and is synced to it. Keying the widgets "pilot_id" directly
    lost the choice on a page switch, because Streamlit drops a widget's state
    when the page that drew it isn't shown (caught by the AppTest suite)."""
    rows = c.execute("SELECT id, title, status FROM pilots ORDER BY id").fetchall()
    if not rows:
        st.info("No pilots yet. Add one on the **New idea** page.", icon=":material/lightbulb:")
        st.stop()
    ids = [r["id"] for r in rows]
    names = {r["id"]: f"#{r['id']} {r['title']} · {STATUS_WORDS.get(r['status'], r['status'])}" for r in rows}
    if st.session_state.get("pilot_id") not in ids:
        st.session_state["pilot_id"] = ids[0]
    widget_key = f"pick_pilot_{where}"
    st.session_state[widget_key] = st.session_state["pilot_id"]
    return st.selectbox(label, ids, format_func=names.get, key=widget_key,
                        on_change=_remember_pilot, args=(widget_key,))
