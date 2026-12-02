"""Everything known about one pilot, worked out from the database.

`build()` gathers the measurements for the current round, runs the math in
metrics.py and asks rules.py for a recommendation. Reports and the CLI only
ever show what's in this dictionary.
"""

import db
import metrics as m
import rules


def build(conn, pilot_id):
    settings = db.get_settings(conn)
    p = db.pilot(conn, pilot_id)
    round_ = p["round"]
    metric_rows = []
    for met in db.metrics(conn, pilot_id):
        base = m.summary(db.values(conn, met["id"], "baseline"))
        pil = m.summary(db.values(conn, met["id"], "pilot", round_))
        row = {**met, "baseline": base, "pilot": pil}
        if met["kind"] == "primary":
            row["improvement"] = m.improvement(base["mean"], pil["mean"], met["direction"])
        else:
            row["worsening"] = m.worsening(base["mean"], pil["mean"], met["direction"])
        metric_rows.append(row)

    primary = next((r for r in metric_rows if r["kind"] == "primary"), None)
    one_time, per_year = m.cost_totals(db.costs(conn, pilot_id), settings["hourly_rate"])
    hours = value = None
    if primary is not None:
        hours = m.hours_saved_per_year(primary["baseline"]["mean"], primary["pilot"]["mean"],
                                       primary["unit"], p["volume_per_week"], settings)
        value = None if hours is None else hours * settings["hourly_rate"]

    card = {
        "pilot": p,
        "settings": settings,
        "round": round_,
        "metrics": metric_rows,
        "primary": primary,
        "guardrails": [r for r in metric_rows if r["kind"] == "guardrail"],
        "hours_saved_per_year": hours,
        "value_per_year": value,
        "cost_one_time": one_time,
        "cost_per_year": per_year,
        "roi": m.roi(value, one_time, per_year),
        "payback_months": m.payback_months(value, one_time, per_year),
    }
    card["recommendation"] = rules.recommend(card, settings)
    return card


def portfolio(conn):
    """Every pilot by stage, plus totals for leaders."""
    pilots = [dict(r) for r in conn.execute("SELECT * FROM pilots ORDER BY id")]
    cards = {p["id"]: build(conn, p["id"]) for p in pilots}
    by_status = {}
    for p in pilots:
        by_status.setdefault(p["status"], []).append(p)
    live = [c for c in cards.values() if c["pilot"]["status"] in ("scaled", "handed_off")]
    gate2 = [d for d in db.decisions(conn) if d["gate"] == "gate2"]
    return {
        "pilots": pilots,
        "cards": cards,
        "by_status": by_status,
        "hours_saved_by_scaled": sum(c["hours_saved_per_year"] or 0 for c in live),
        "value_by_scaled": sum(c["value_per_year"] or 0 for c in live),
        "gate2_decisions": len(gate2),
        "overrules": sum(d["overruled"] for d in gate2),
    }
