import streamlit as st

import app_state as s
import coach
import lifecycle as lc
from rules import num

c = s.conn()
EXAMPLE_CASE = "daily-safety-reports"


@st.cache_data
def recorded_example():
    """A real Opus draft from the eval run (evals/runs/intake), cleaned by validate.intake like a live one."""
    import json
    import sys
    from pathlib import Path

    import validate
    here = Path(__file__).resolve().parents[1]
    trace = here / "evals" / "runs" / "intake" / "baseline" / "traces" / f"{EXAMPLE_CASE}_rep0.json"
    if not trace.exists():
        return None
    sys.path.insert(0, str(here / "evals"))
    import cases
    text = cases.get(EXAMPLE_CASE)["text"]
    answer = json.loads(json.loads(trace.read_text())[-1]["content"])
    draft, removed = validate.intake(answer, text)
    return {"text": text, "result": {"draft": draft, "removed": removed,
                                     "info": {"model": "claude-opus-5-5 (recorded)", "input_tokens": "-",
                                              "output_tokens": "-", "fallback_used": False}}}


SOURCE = {"from_you": ("you said", "green"), "suggested": ("suggested, please confirm", "violet"),
          "missing": ("missing", "gray")}

mode = st.segmented_control("How do you want to start?", ["Describe it (Claude drafts)", "Fill in the form"],
                            default="Describe it (Claude drafts)", required=True, key="idea_mode")

if mode == "Describe it (Claude drafts)":
    st.caption("Describe a slow or error-prone task in your own words: what happens, how long it takes, "
               "how often, and what kind of data is involved. Claude drafts the submission and asks about "
               "what's missing. It never fills in a number you didn't give.")
    if s.demo_mode():
        # No key in the cloud: show a real draft Claude wrote during the eval instead, put
        # through the same validator and the same display as a live one.
        st.info(s.CLAUDE_OFF, icon=":material/key_off:")
        example = recorded_example()
        if example:
            st.markdown(f"**Here is a real draft Claude wrote during the eval**, for this description:\n\n"
                        f"> {example['text']}")
            st.session_state["coach_result"] = example["result"]
    with st.form("coach_form", border=False):
        text = st.text_area("Your description", height=160, max_chars=coach.MAX_SUBMISSION_CHARS, key="coach_text",
                            disabled=s.demo_mode())
        if st.form_submit_button("Draft it with Claude", type="primary", icon=":material/edit_note:",
                                 help="One paid Claude call (a few cents).", disabled=s.demo_mode()):
            if not text.strip():
                st.error("Write a description first.")
            else:
                with st.spinner("Claude is drafting…"):
                    try:
                        st.session_state["coach_result"] = coach.coach_intake(text)
                    except (coach.CoachError, ValueError) as e:
                        st.error(f"Drafting failed: {e}", icon=":material/error:")

    result = st.session_state.get("coach_result")
    if result:
        d = result["draft"]
        st.subheader("Draft")
        for name, f in d["fields"].items():
            word, color = SOURCE[f["source"]]
            st.markdown(f"**{name.replace('_', ' ').capitalize()}** :{color}-badge[{word}]  \n{f['value'] or '—'}")
        if d["stated_numbers"]:
            st.markdown("**Numbers you gave**")
            for n in d["stated_numbers"]:
                st.markdown(f"- {n['what'].replace('_', ' ')}: **{num(n['value'])} {n['unit']}** — “{n['quote']}”")
        if d["suggested_metrics"]:
            st.markdown("**Suggested metrics** :violet-badge[please confirm]")
            for m in d["suggested_metrics"]:
                st.markdown(f"- [{m['kind']}] **{m['name']}** ({m['unit']}, {m['direction']} is better)  \n"
                            f"  How to measure: {m['how_to_measure']}")
        if d["questions"]:
            st.warning("\n".join(f"- {q}" for q in d["questions"]), title="Questions before Gate 1",
                       icon=":material/help:")
        if d["notes"]:
            st.caption(d["notes"])
        if result["removed"]:
            with st.expander(f"Removed by the checker ({len(result['removed'])})"):
                for r in result["removed"]:
                    st.markdown(f"- {r}")
        info = result["info"]
        st.caption(f"{info['model']} · {info['input_tokens']} in / {info['output_tokens']} out tokens"
                   + (" · fallback model used" if info["fallback_used"] else ""))

        with st.container(horizontal=True, vertical_alignment="center"):
            accept = st.checkbox("Also save Claude's suggestions", key="accept_suggestions",
                                 help="Without this, only what you said is saved; you can add the rest on the "
                                      "Pilot page.")
            if st.button("Save as a new idea", type="primary", icon=":material/save:", key="save_draft"):
                try:
                    new_id, skipped = coach.save_draft(c, d, accept, actor=st.session_state.get("actor") or None)
                except (lc.StepError, ValueError) as e:
                    st.error(str(e), icon=":material/block:")
                else:
                    st.session_state["pilot_id"] = new_id
                    st.session_state.pop("coach_result", None)
                    st.session_state["flash"] = f"Saved as pilot #{new_id}." + (
                        f" Not saved: {', '.join(skipped)}." if skipped else "")
                    st.switch_page("app_pages/pilot.py")

else:
    with st.form("manual_form", border=False):
        title = st.text_input("Title")
        cols = st.columns(2)
        team = cols[0].text_input("Team")
        submitter = cols[1].text_input("Submitted by")
        problem = st.text_area("Problem")
        current = st.text_area("How it's done now")
        approach = st.text_area("AI approach (optional)")
        cols = st.columns(3)
        tool = cols[0].text_input("Tool (optional)")
        sens = cols[1].selectbox("Data sensitivity", lc.SENSITIVITY, index=None)
        volume = cols[2].number_input("Times per week", min_value=0.0, step=1.0, value=None)
        if st.form_submit_button("Add idea", type="primary", icon=":material/add:"):
            fields = {k: v for k, v in {"team": team, "submitter": submitter, "problem": problem,
                                        "current_process": current, "approach": approach, "tool": tool,
                                        "data_sensitivity": sens, "volume_per_week": volume}.items() if v}
            try:
                new_id = lc.add_pilot(c, title, actor=submitter or None, **fields)
            except (lc.StepError, ValueError) as e:
                st.error(str(e), icon=":material/block:")
            else:
                st.session_state["pilot_id"] = new_id
                st.session_state["flash"] = f"Added pilot #{new_id}."
                st.switch_page("app_pages/pilot.py")
