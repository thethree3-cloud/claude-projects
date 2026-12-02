"""The handoff one-pager for the team taking over a scaled pilot. Code only, no AI.

It's the document the new owner relies on, so every line comes from the
database and the scorecard math: what the tool does, how it was proven, what
it's worth, the guardrail levels to keep watching, the checklist, and the
decisions. Markdown, so it can go in a wiki, a Teams post or an email.
"""

import db
import lifecycle as lc
import scorecard
from rules import num, pct

ELIGIBLE = ("scaled", "handed_off")
CHECKLIST = (("owner", "Owner"), ("support_contact", "Support contact"), ("user_guide", "User guide"),
             ("security_brief", "Security brief"), ("training_done", "Training done"))


def _line(text):
    """One line of user text: no line breaks, no markdown headings or table pipes."""
    return " ".join(str(text or "-").split()).replace("|", "/").lstrip("#").strip() or "-"


def _money(x):
    return "n/a" if x is None else f"${x:,.0f}"


def watch_level(m, limit):
    """The guardrail value that would break the rule, worked out from the baseline."""
    base = m["baseline"]["mean"]
    if base is None:
        return None
    return base * (1 + limit) if m["direction"] == "lower" else base * (1 - limit)


def render(conn, pilot_id):
    card = scorecard.build(conn, pilot_id)
    p, s = card["pilot"], card["settings"]
    if p["status"] not in ELIGIBLE:
        raise ValueError(f"the handoff one-pager is for scaled pilots (this one is '{p['status']}')")
    h = db.handoff(conn, pilot_id) or {}
    missing = lc.missing_handoff(conn, pilot_id)
    handed = next((e["at"][:10] for e in reversed(db.events(conn, pilot_id)) if e["to_status"] == "handed_off"), None)
    prim = card["primary"]

    out = [f"# Handoff: {_line(p['title'])}", "",
           f"**Status:** {'handed off on ' + handed if handed else 'scaled, handoff in progress'} · "
           f"**Owner:** {_line(h.get('owner'))} · **Support:** {_line(h.get('support_contact'))}", "",
           "## What it does", "",
           f"- **Problem:** {_line(p['problem'])}",
           f"- **How it was done before:** {_line(p['current_process'])}",
           f"- **AI approach:** {_line(p['approach'])}",
           f"- **Tool:** {_line(p['tool'])} · **Data it sees:** {_line(p['data_sensitivity'])}"
           + (" (confirm the tool stays approved for this data)" if p["data_sensitivity"] in ("confidential", "restricted")
              else ""),
           f"- **How often:** {num(p['volume_per_week']) if p['volume_per_week'] is not None else '-'} times per week",
           "", "## How it was proven", ""]
    if prim:
        out.append(f"- **{_line(prim['name'])}:** {num(prim['baseline']['mean'])} → {num(prim['pilot']['mean'])} "
                   f"{_line(prim['unit'])} ({pct(prim['improvement'])} better; {prim['baseline']['n']} baseline and "
                   f"{prim['pilot']['n']} pilot samples, round {card['round']})")
    for g in card["guardrails"]:
        held = "held" if g["worsening"] == 0 else f"{pct(g['worsening'])} worse"
        out.append(f"- **{_line(g['name'])}** (quality guardrail): {num(g['baseline']['mean'])} → "
                   f"{num(g['pilot']['mean'])} {_line(g['unit'])}, {held}")
    out.append(f"- **Rules:** {_line(card['recommendation']['because'])}")
    for d in [d for d in db.decisions(conn, pilot_id) if d["gate"] == "gate2"]:
        over = f", overruling the rules ({d['recommendation']})" if d["overruled"] else ""
        out.append(f"- **Gate 2, round {d['round']}:** {d['decision']}{over}"
                   + (f": {_line(d['reason'])}" if d["reason"] else ""))

    out += ["", "## What it's worth", "",
            f"- **Hours saved per year:** {num(card['hours_saved_per_year'])} · **Value:** {_money(card['value_per_year'])} "
            f"(at {_money(s['hourly_rate'])}/hour, {num(s['working_weeks'])} weeks)",
            f"- **Costs:** {_money(card['cost_one_time'])} one-time + {_money(card['cost_per_year'])} per year · "
            f"**First-year ROI:** {pct(card['roi'])}",
            "", "## Keep watching", ""]
    for g in card["guardrails"]:
        level = watch_level(g, s["guardrail_limit"])
        word = "above" if g["direction"] == "lower" else "below"
        out.append(f"- **{_line(g['name'])}:** it ran at {num(g['pilot']['mean'])} {_line(g['unit'])} in the pilot. "
                   f"If it goes {word} **{num(level)}** ({pct(s['guardrail_limit'])} worse than the "
                   f"{num(g['baseline']['mean'])} baseline), the pilot's own rule would have said change it. "
                   "Measure it the same way and raise it with the owner.")
    if prim:
        out.append(f"- **{_line(prim['name'])}:** spot-check it now and then. The value above assumes "
                   f"{num(prim['pilot']['mean'])} {_line(prim['unit'])} per task.")

    out += ["", "## Handoff checklist" + (" (complete)" if not missing else f" ({len(missing)} still to do)"), ""]
    for key, label in CHECKLIST:
        value = h.get(key)
        detail = f": {_line(value)}" if key in ("owner", "support_contact") and value else ""
        out.append(f"- [{'x' if value else ' '}] {label}{detail}")
    out += ["", "_Generated from the AI Pilot Scorecard by code, not AI. Numbers are from the pilot's recorded "
                "measurements._", ""]
    return "\n".join(out)
