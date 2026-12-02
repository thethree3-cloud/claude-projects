import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

import app_state as s
import coach
import db
import handoff
import lifecycle as lc
import report
import scorecard
import writeup
from rules import num, pct

c = s.conn()
pid = s.pick_pilot(c, "pilot")
card = scorecard.build(c, pid)
p, rec, settings = card["pilot"], card["recommendation"], card["settings"]
status = p["status"]

# --- Header -----------------------------------------------------------------------

st.header(p["title"], anchor=False)
with st.container(horizontal=True, vertical_alignment="center"):
    s.status_badge(status)
    st.caption(f"Round {card['round']} · Team {p['team'] or '-'} · Tool {p['tool'] or '-'} · "
               f"Data {p['data_sensitivity'] or '-'} · "
               f"{num(p['volume_per_week']) if p['volume_per_week'] is not None else '-'} per week")
    st.download_button("Report (HTML)", report.render_pilot(c, pid), file_name=f"pilot_{pid}.html",
                       mime="text/html", icon=":material/download:", on_click="ignore", key="dl_report")

measured = card["primary"] is not None and card["primary"]["pilot"]["n"] > 0
if measured or status in ("results_in", "scaled", "stopped", "handed_off"):
    word, color = s.OUTCOME[rec["outcome"]]
    alert = {"green": st.success, "orange": st.warning, "red": st.error, "blue": st.info}[color]
    label = "Rules recommend" if status in ("pilot_running", "results_in") else "Rules said"
    alert(rec["because"], title=f"{label}: {word} ({rec['rule']})", icon=":material/gavel:")

with st.expander("The idea", expanded=status in ("idea", "submitted", "needs_info")):
    st.table(pd.DataFrame({"": ["Problem", "How it's done now", "AI approach", "Submitted by"],
                           " ": [p["problem"] or "-", p["current_process"] or "-", p["approach"] or "-",
                                 p["submitter"] or "-"]}).set_index(""), alt="The pilot's intake fields")

# --- Scorecard --------------------------------------------------------------------

if card["metrics"]:
    st.subheader("Before and after")
    st.dataframe(pd.DataFrame([{
        "Metric": m["name"], "Unit": m["unit"], "Kind": m["kind"], "Better when": m["direction"],
        "Baseline": m["baseline"]["mean"], "Baseline n": m["baseline"]["n"],
        "Pilot": m["pilot"]["mean"], "Pilot n": m["pilot"]["n"],
        "Change": (f"{pct(m['improvement'])} better" if (m.get("improvement") or 0) >= 0 else
                   f"{pct(-m['improvement'])} worse") if m["kind"] == "primary" and m.get("improvement") is not None
        else ("held" if m.get("worsening") == 0 else f"{pct(m['worsening'])} worse" if m.get("worsening") else None),
    } for m in card["metrics"]]), hide_index=True, alt="Baseline against this round's pilot numbers",
        column_config={"Baseline": st.column_config.NumberColumn(format="%.2f"),
                       "Pilot": st.column_config.NumberColumn(format="%.2f")})
    with st.container(horizontal=True):
        st.metric("Hours saved per year", num(card["hours_saved_per_year"]), border=True)
        st.metric("Value per year", s.money(card["value_per_year"]), border=True)
        st.metric("Costs", f"{s.money(card['cost_one_time'])} + {s.money(card['cost_per_year'])}/yr", border=True)
        st.metric("First-year ROI", pct(card["roi"]), border=True)
        st.metric("Payback", "n/a" if card["payback_months"] is None else f"{num(card['payback_months'])} mo",
                  border=True)
    st.caption(f"At {s.money(settings['hourly_rate'])} per hour and {num(settings['working_weeks'])} working weeks. "
               f"Thresholds: {num(settings['min_samples'])} samples per phase, {pct(settings['improvement_target'])} "
               f"target, guardrails may worsen by at most {pct(settings['guardrail_limit'])}.")


# --- Results write-up (Claude) and handoff one-pager (code) -------------------------

if status in writeup.ELIGIBLE:
    st.subheader("Summary for leaders")
    saved = writeup.latest(c, pid)
    if saved:
        w = saved["content"]
        with st.container(border=True):
            st.markdown(f"**{w['headline']}**")
            for key, label in (("what_we_tried", "What we tried"), ("results", "Results"), ("guardrail", "Quality"),
                               ("decision", "Decision")):
                if w[key]:
                    st.markdown(f"*{label}:* {w[key]}")
            for step in w["next_steps"]:
                st.markdown(f"- {step}")
            st.caption(f"Written by Claude ({saved['model']}), checked by code: every number is from the results "
                       "and the outcome matches the decision."
                       + (f" The checker removed {len(saved['removed'])} item(s)." if saved["removed"] else ""))
    if s.demo_mode():
        st.button("Write a summary with Claude", icon=":material/summarize:", key=f"writeup_{pid}", disabled=True,
                  help="Turned off in the public demo.")
        st.caption(s.CLAUDE_OFF)
    elif st.button("Write a new summary" if saved else "Write a summary with Claude", icon=":material/summarize:",
                   key=f"writeup_{pid}", help="One paid Claude call (a few cents). Saved only if it passes the checks."):
        try:
            result = writeup.write_up(c, pid)
        except (coach.CoachError, ValueError) as e:
            st.error(f"Write-up failed: {e}", icon=":material/error:")
        else:
            if result["accepted"]:
                st.session_state["flash"] = "Summary written and checked."
                st.rerun()
            st.error(f"The checker rejected the summary: {result['rejected']}. Nothing was saved.",
                     icon=":material/block:")

if status in handoff.ELIGIBLE:
    st.download_button("Handoff one-pager (Markdown)", handoff.render(c, pid), file_name=f"handoff_pilot_{pid}.md",
                       mime="text/markdown", icon=":material/description:", on_click="ignore", key=f"handoff_doc_{pid}",
                       help="For the team taking it over: what it does, how it was proven, what to keep watching. "
                            "Written by code, not AI.")

# --- Next step --------------------------------------------------------------------

def measurement_form(phase):
    """One number for one metric, plus CSV import. Baseline before the pilot, pilot numbers during a round."""
    names = [m["name"] for m in db.metrics(c, pid)]
    if not names:
        st.info("Add a metric first.", icon=":material/info:")
        return
    with st.form(f"measure_{phase}_{pid}", clear_on_submit=True, border=False):
        cols = st.columns([3, 2, 2, 3], vertical_alignment="bottom")
        metric = cols[0].selectbox("Metric", names, key=f"m_metric_{phase}_{pid}")
        value = cols[1].number_input("Value", min_value=0.0, step=1.0, value=None, key=f"m_value_{phase}_{pid}")
        when = cols[2].date_input("Measured on", value=None, key=f"m_on_{phase}_{pid}")
        source = cols[3].text_input("Source", placeholder="stopwatch, log, tally…", key=f"m_source_{phase}_{pid}")
        if st.form_submit_button(f"Add {phase} number", icon=":material/add:"):
            if value is None:
                st.error("Enter a value.")
            else:
                s.run_step(lc.add_measurement, c, pid, metric, phase, value,
                           measured_on=when.isoformat() if when else None, source=source or None,
                           success=f"Added {num(value)} to {metric}.")
    upload = st.file_uploader("Or import a CSV (metric, phase, value[, measured_on, source, note])", type="csv",
                              key=f"csv_{phase}_{pid}")
    if upload is not None and st.button("Import CSV", icon=":material/upload_file:", key=f"csv_go_{phase}_{pid}"):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "upload.csv"
            path.write_bytes(upload.getvalue())
            s.run_step(lc.import_csv, c, pid, path, success="CSV imported.")


def plan_check_panel():
    record = coach.pilot_record(c, pid)
    st.markdown("**Plan check**")
    for issue in coach.code_checks(record):
        st.markdown(f":{'red' if issue['severity'] == 'blocker' else 'orange' if issue['severity'] == 'warning' else 'gray'}"
                    f"-badge[{issue['severity']}] {issue['message']}")
    if not coach.code_checks(record):
        st.markdown(":green-badge[ok] Code found nothing missing.")
    key = f"check_{pid}"
    if s.demo_mode():
        st.button("Ask Claude to review the plan", icon=":material/rate_review:", key=f"check_go_{pid}",
                  disabled=True, help="Turned off in the public demo.")
        st.caption(s.CLAUDE_OFF)
    elif st.button("Ask Claude to review the plan", icon=":material/rate_review:", key=f"check_go_{pid}",
                   help="One paid Claude call (a few cents). Code checks above are free."):
        try:
            st.session_state[key] = coach.check_plan(c, pid)
        except (coach.CoachError, ValueError) as e:
            st.error(f"Claude review failed: {e}", icon=":material/error:")
    result = st.session_state.get(key)
    if result:
        for issue in result["claude"]["issues"]:
            st.markdown(f":violet-badge[{issue['severity']}] ({issue['topic']}) {issue['message']}")
        if not result["claude"]["issues"]:
            st.markdown(":violet-badge[Claude] No further issues.")
        if result["claude"]["summary"]:
            st.caption(result["claude"]["summary"])
        if result["removed"]:
            with st.expander(f"Removed by the checker ({len(result['removed'])})"):
                for r in result["removed"]:
                    st.markdown(f"- {r}")


st.subheader("Next step")
with st.container(border=True):
    actor = st.text_input("Your name (recorded with each step)", key="actor", placeholder="e.g. Ops Director")

    if status in ("idea", "needs_info"):
        missing = [f for f in lc.REQUIRED_TO_SUBMIT if not p.get(f)]
        if missing:
            st.warning(f"Fill in before submitting: {', '.join(missing)}.", icon=":material/edit_note:")
        with st.form(f"intake_{pid}", border=False):
            title = st.text_input("Title", p["title"])
            cols = st.columns(2)
            team = cols[0].text_input("Team", p["team"] or "")
            tool = cols[1].text_input("Tool", p["tool"] or "")
            problem = st.text_area("Problem", p["problem"] or "")
            current = st.text_area("How it's done now", p["current_process"] or "")
            approach = st.text_area("AI approach", p["approach"] or "")
            cols = st.columns(2)
            sens = cols[0].selectbox("Data sensitivity", lc.SENSITIVITY, index=lc.SENSITIVITY.index(p["data_sensitivity"])
                                     if p["data_sensitivity"] in lc.SENSITIVITY else None)
            volume = cols[1].number_input("Times per week", min_value=0.0, value=p["volume_per_week"], step=1.0)
            if st.form_submit_button("Save intake", icon=":material/save:"):
                fields = {"title": title, "team": team or None, "tool": tool or None, "problem": problem or None,
                          "current_process": current or None, "approach": approach or None,
                          "data_sensitivity": sens, "volume_per_week": volume}
                s.run_step(lc.update_pilot, c, pid, **fields, success="Intake saved.")
        if st.button("Submit to Gate 1", type="primary", icon=":material/send:", key=f"submit_{pid}"):
            s.run_step(lc.submit, c, pid, actor or None, success="Submitted to Gate 1.")
        plan_check_panel()

    elif status == "submitted":
        plan_check_panel()
        with st.form(f"gate1_{pid}", border=False):
            decision = st.segmented_control("Gate 1 decision", ["approve", "needs_info", "reject"], required=True,
                                            default="approve", key=f"g1_{pid}")
            reason = st.text_area("Reason (required to reject or ask for info)")
            if st.form_submit_button("Record Gate 1 decision", type="primary", icon=":material/gavel:"):
                s.run_step(lc.gate1, c, pid, decision, actor, reason or None, success=f"Gate 1: {decision}.")

    elif status == "approved":
        st.markdown("Set up the pilot, then take the **baseline** numbers before it starts. "
                    "Once the baseline is locked, it can't be changed.")
        with st.expander("Metrics", expanded=not card["metrics"]):
            for m in card["metrics"]:
                st.markdown(f"- **{m['name']}** ({m['unit']}) · {m['kind']} · {m['direction']} is better")
            with st.form(f"metric_{pid}", clear_on_submit=True, border=False):
                cols = st.columns([3, 2, 2, 2], vertical_alignment="bottom")
                name = cols[0].text_input("Metric name", placeholder="minutes per report")
                unit = cols[1].text_input("Unit", placeholder="minutes")
                kind = cols[2].selectbox("Kind", ["primary", "guardrail"])
                direction = cols[3].selectbox("Better when", ["lower", "higher"])
                if st.form_submit_button("Add metric", icon=":material/add:"):
                    s.run_step(lc.add_metric, c, pid, name.strip(), unit.strip(), kind, direction,
                               success=f"Added {kind} metric.")
        with st.form(f"volume_{pid}", border=False):
            cols = st.columns([2, 3], vertical_alignment="bottom")
            volume = cols[0].number_input("Times per week the task happens", min_value=0.0, step=1.0,
                                          value=p["volume_per_week"])
            if cols[1].form_submit_button("Save volume", icon=":material/save:"):
                s.run_step(lc.update_pilot, c, pid, volume_per_week=volume, success="Volume saved.")
        with st.expander("Baseline numbers", expanded=bool(card["metrics"])):
            measurement_form("baseline")
        with st.expander("Costs"):
            for cost in db.costs(c, pid):
                st.markdown(f"- {cost['category']}: {num(cost['amount'])} {cost['unit']} ({cost['recurrence'].replace('_', ' ')})")
            with st.form(f"cost_{pid}", clear_on_submit=True, border=False):
                cols = st.columns(4, vertical_alignment="bottom")
                category = cols[0].selectbox("Category", ["build", "training", "license", "api", "other"])
                amount = cols[1].number_input("Amount", min_value=0.0, step=1.0)
                unit = cols[2].selectbox("Unit", ["hours", "usd"])
                recurrence = cols[3].selectbox("Recurrence", ["one_time", "per_year"])
                if st.form_submit_button("Add cost", icon=":material/add:"):
                    s.run_step(lc.add_cost, c, pid, category, amount, unit, recurrence, success="Cost added.")
        plan_check_panel()
        if st.button("Lock the baseline", type="primary", icon=":material/lock:", key=f"baseline_{pid}"):
            s.run_step(lc.set_baseline, c, pid, actor or None, success="Baseline locked.")

    elif status == "baseline_set":
        st.markdown("The baseline is locked. Start the pilot when the team is ready.")
        if st.button("Start the pilot", type="primary", icon=":material/play_arrow:", key=f"start_{pid}"):
            s.run_step(lc.start, c, pid, actor or None, success="Pilot running.")

    elif status == "pilot_running":
        st.markdown(f"Round {card['round']} is running. Add the pilot's numbers, then close the round for Gate 2.")
        measurement_form("pilot")
        if st.button("Close the round for Gate 2", type="primary", icon=":material/flag:", key=f"results_{pid}"):
            s.run_step(lc.results_in, c, pid, actor or None, success="Round closed. Ready for Gate 2.")

    elif status == "results_in":
        word, _ = s.OUTCOME[rec["outcome"]]
        st.markdown(f"The rules recommend **{word}**. You make the call; overruling them needs a reason.")
        with st.form(f"gate2_{pid}", border=False):
            decision = st.segmented_control("Gate 2 decision", list(lc.GATE2_DECISIONS), required=True,
                                            default=rec["outcome"], key=f"g2_{pid}",
                                            format_func=lambda d: s.OUTCOME[d][0])
            reason = st.text_area("Reason (required to stop or overrule)")
            if st.form_submit_button("Record Gate 2 decision", type="primary", icon=":material/gavel:"):
                s.run_step(lc.gate2, c, pid, decision, actor, reason or None, success=f"Gate 2: {decision}.")

    elif status == "scaled":
        h = db.handoff(c, pid) or {}
        with st.form(f"handoff_{pid}", border=False):
            cols = st.columns(2)
            owner = cols[0].text_input("Owner", h.get("owner") or "")
            support = cols[1].text_input("Support contact", h.get("support_contact") or "")
            with st.container(horizontal=True):
                guide = st.checkbox("User guide", bool(h.get("user_guide")))
                brief = st.checkbox("Security brief", bool(h.get("security_brief")))
                trained = st.checkbox("Training done", bool(h.get("training_done")))
            if st.form_submit_button("Save checklist", icon=":material/save:"):
                s.run_step(lc.update_handoff, c, pid, owner=owner or None, support_contact=support or None,
                           user_guide=guide, security_brief=brief, training_done=trained, success="Checklist saved.")
        missing = lc.missing_handoff(c, pid)
        if missing:
            words = {"owner": "owner", "support_contact": "support contact", "user_guide": "user guide",
                     "security_brief": "security brief", "training_done": "training"}
            st.caption(f"Still to do: {', '.join(words[m] for m in missing)}. Handing off needs all five.")
        if st.button("Mark handed off", type="primary", icon=":material/handshake:", key=f"handoff_{pid}",
                     disabled=bool(missing)):
            s.run_step(lc.hand_off, c, pid, actor or None, success="Handed off.")

    else:
        st.markdown(f"This pilot is **{s.STATUS_WORDS[status].lower()}**. Nothing more to do.")

# --- History ----------------------------------------------------------------------

with st.expander("History"):
    st.dataframe(pd.DataFrame([{
        "When (UTC)": e["at"].replace("T", " ").replace("+00:00", ""),
        "Step": (f"{s.STATUS_WORDS.get(e['from_status'], e['from_status'])} → " if e["from_status"] else "")
        + s.STATUS_WORDS.get(e["to_status"], e["to_status"]),
        "By": e["actor"], "Note": e["reason"]} for e in db.events(c, pid)]),
        hide_index=True, alt="Every step this pilot has taken")
    for d in db.decisions(c, pid):
        flag = " · **overruled**" if d["overruled"] else ""
        rules_said = f" (rules said {d['recommendation']}{flag})" if d["recommendation"] else ""
        st.markdown(f"- {'Gate 1' if d['gate'] == 'gate1' else 'Gate 2'}, round {d['round']}: "
                    f"**{d['decision']}**{rules_said} by {d['decided_by']}" + (f": {d['reason']}" if d["reason"] else ""))
