import pandas as pd
import streamlit as st

import app_state as s
import db
import report
import scorecard
from lifecycle import STATUSES
from rules import pct

c = s.conn()
pf = scorecard.portfolio(c)
scaled = sum(len(pf["by_status"].get(x, [])) for x in ("scaled", "handed_off"))

with st.container(horizontal=True):
    st.metric("Hours saved per year", f"{pf['hours_saved_by_scaled']:,.0f}", border=True,
              help="From scaled and handed-off pilots only.")
    st.metric("Value per year", s.money(pf["value_by_scaled"]), border=True,
              help="Hours saved times the hourly rate in Settings.")
    st.metric("Scaled or handed off", scaled, border=True)
    st.metric("Stopped, with lessons", len(pf["by_status"].get("stopped", [])), border=True)
    st.metric("Recommendations overruled", pf["overrules"], border=True,
              help=f"Out of {pf['gate2_decisions']} Gate 2 decisions.")

st.subheader("By stage")
with st.container(horizontal=True):
    for status in STATUSES:
        n = len(pf["by_status"].get(status, []))
        if n:
            st.metric(s.STATUS_WORDS[status], n, border=True, width="content")

st.subheader("All pilots")
rows = []
order = {st_: i for i, st_ in enumerate(("idea", "submitted", "needs_info", "approved", "baseline_set",
                                          "pilot_running", "results_in", "scaled", "handed_off", "stopped", "rejected"))}
for p in sorted(pf["pilots"], key=lambda p: (order.get(p["status"], 99), p["id"])):
    card = pf["cards"][p["id"]]
    prim = card["primary"]
    measured = prim is not None and prim["pilot"]["n"] > 0
    live = p["status"] in ("pilot_running", "results_in") and prim is not None
    rows.append({
        "#": p["id"], "Pilot": p["title"], "Team": p["team"], "Stage": s.STATUS_WORDS[p["status"]],
        "Round": p["round"],
        "Primary change": pct(prim["improvement"]) if measured and prim["improvement"] is not None else "—",
        "Hours / year": f"{card['hours_saved_per_year']:,.0f}" if measured and card["hours_saved_per_year"] is not None
        else "—",
        "Rules say": s.OUTCOME[card["recommendation"]["outcome"]][0] if live else "—",
    })
st.dataframe(pd.DataFrame(rows), hide_index=True, alt="Every pilot with its stage, change and hours saved",
             column_config={"#": st.column_config.NumberColumn(width="small"),
                            "Hours / year": st.column_config.TextColumn(alignment="right")})

with st.container(horizontal=True, vertical_alignment="bottom"):
    s.pick_pilot(c, "portfolio", label="Open a pilot")
    if st.button("Open", icon=":material/arrow_forward:", key="open_pilot"):
        st.switch_page("app_pages/pilot.py")
    st.download_button("Portfolio page (HTML)", report.render_portfolio(c, links=False),
                       file_name="portfolio.html", mime="text/html", icon=":material/download:", on_click="ignore")

lessons = [d for d in db.decisions(c) if d["gate"] == "gate2" and d["decision"] == "stop"]
if lessons:
    st.subheader("Lessons from stopped pilots")
    for d in lessons:
        st.info(d["reason"], title=pf["cards"][d["pilot_id"]]["pilot"]["title"], icon=":material/school:")
