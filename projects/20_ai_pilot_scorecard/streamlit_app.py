"""AI Pilot Scorecard: Streamlit app (Slice 4).

    streamlit run streamlit_app.py

Uses data/demo.db (the fictional demo company, built on first run) unless
PILOT_SCORECARD_DB points at another database file.
"""

import streamlit as st

import app_state

st.set_page_config(page_title="AI Pilot Scorecard", page_icon=":material/rule:", layout="wide")

page = st.navigation(
    [
        st.Page("app_pages/portfolio.py", title="Portfolio", icon=":material/dashboard:", default=True,
                help="Every AI pilot by stage, hours and dollars saved by scaled pilots, lessons from stopped ones."),
        st.Page("app_pages/pilot.py", title="Pilot", icon=":material/science:",
                help="One pilot's scorecard and its next step: gates, measurements, costs and handoff."),
        st.Page("app_pages/new_idea.py", title="New idea", icon=":material/lightbulb:",
                help="Describe a slow task in your own words and let Claude draft it, or fill in the form yourself."),
        st.Page("app_pages/settings.py", title="Settings", icon=":material/tune:",
                help="Thresholds and the hourly rate the rules and math use."),
    ],
    position="top",
)

st.title(page.title, icon=page.icon)
if app_state.demo_mode():
    st.info("A fictional construction company. Your changes are only visible to you and disappear when you "
            "close the tab. Claude features are turned off here; [see how they measured]"
            f"({app_state.RESULTS_URL}).", title="Public demo", icon=":material/science:")
else:
    st.caption(f"Database: `{app_state.db_path().name}` · The math and the decisions are fixed rules in code, not AI.")
app_state.show_flash()
page.run()
