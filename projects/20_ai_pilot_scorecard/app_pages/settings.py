import streamlit as st

import app_state as s
import db
import demo

c = s.conn()
current = db.get_settings(c)

st.caption("The rules and the math read these. Every report shows the values that were used.")
with st.form("settings_form", border=False):
    cols = st.columns(3)
    rate = cols[0].number_input("Hourly rate ($)", min_value=0.0, value=float(current["hourly_rate"]), step=5.0,
                                help="Loaded cost of one hour of work. Prices time saved and hours in costs.")
    weeks = cols[1].number_input("Working weeks per year", min_value=1, value=int(current["working_weeks"]))
    hours_day = cols[2].number_input("Hours per day", min_value=1, value=int(current["hours_per_day"]),
                                     help="For metrics measured in days.")
    cols = st.columns(3)
    samples = cols[0].number_input("Minimum samples per phase", min_value=1, value=int(current["min_samples"]))
    target = cols[1].slider("Improvement target", 0, 100, round(current["improvement_target"] * 100), format="%d%%")
    limit = cols[2].slider("Guardrail may get worse by at most", 0, 100, round(current["guardrail_limit"] * 100),
                           format="%d%%")
    if st.form_submit_button("Save settings", type="primary", icon=":material/save:"):
        try:
            for key, value in (("hourly_rate", rate), ("working_weeks", weeks), ("hours_per_day", hours_day),
                               ("min_samples", samples), ("improvement_target", target / 100),
                               ("guardrail_limit", limit / 100)):
                db.set_setting(c, key, value)
        except ValueError as e:
            st.error(str(e), icon=":material/block:")
        else:
            st.session_state["flash"] = "Settings saved."
            st.rerun()

if s.demo_mode() or s.db_path() == s.DEFAULT_DB:
    st.divider()
    st.markdown("**Demo data**")
    st.caption("Rebuild the fictional demo company. Anything you added to the demo database is lost.")
    if st.button("Reset the demo", icon=":material/restart_alt:", key="reset_demo"):
        c.close()
        demo.build(s.db_path())
        st.session_state.pop("pilot_id", None)
        st.session_state["flash"] = "Demo rebuilt."
        st.rerun()
