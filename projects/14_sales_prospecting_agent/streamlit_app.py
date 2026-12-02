"""Sales Prospecting Agent -- lead triage dashboard.

Browses the output of a pipeline.evaluate_lead() batch run (e.g.
run_full_exhibitor_list.py): a sortable, filterable leaderboard of scored
leads with a per-lead drill-down showing the full fit reason and where the
score was grounded (a specific PDF page, or a live web search).

Reads whatever lead CSVs already exist in data/ -- data/ is gitignored, so
this app never ships with real exhibitor data; run the pipeline first to
generate something to view.

Demo mode (PROSPECTING_DEMO=1, set in the public image) reads only demo/: the
committed lead file built by the real pipeline on the fictional trade show (see
demo/BUILD.md), plus the fictional input PDFs for download. It never looks at data/.
"""

import os
from pathlib import Path

import altair as alt
import pandas as pd

import streamlit as st

HERE = Path(__file__).resolve().parent
DEMO_MODE = os.environ.get("PROSPECTING_DEMO") == "1"
# The fictional client's brand (demo only): Brightline gold, signal cyan, night navy.
BRAND_DIR = HERE / "demo" / "brand"

st.set_page_config(
    page_title="Brightline Sensor Co. lead triage (demo)" if DEMO_MODE else "Sales Prospecting Dashboard",
    page_icon=str(BRAND_DIR / "brightline_mark.svg") if DEMO_MODE else ":material/storefront:",
    layout="wide",
)

DEMO_DIR = HERE / "demo"
DEMO_LEADS = DEMO_DIR / "demo_leads.csv"
DEMO_PDFS = [
    ("Exhibitor list (pipeline input)", "sample_expo_exhibitors.pdf"),
    ("Exhibitor profiles (the pages the sources cite)", "sample_exhibitor_profiles.pdf"),
]
README_URL = (
    "https://github.com/thethree3-cloud/claude-projects/tree/main/"
    "projects/14_sales_prospecting_agent#readme"
)
# Overridable so tests can point it at a temp folder.
DATA_DIR = Path(os.environ.get("PROSPECTING_DATA_DIR", HERE / "data"))
PREFERRED_FILE = "full_real_exhibitor_run.csv"

BAND_ORDER = ["High", "Medium", "Low", "Unknown"]
BAND_BADGE_COLOR = {"High": "green", "Medium": "orange", "Low": "gray", "Unknown": "blue"}
BAND_ICON = {
    "High": ":material/local_fire_department:",
    "Medium": ":material/trending_up:",
    "Low": ":material/trending_flat:",
    "Unknown": ":material/help:",
}
# Chart colors for each band: the same hues as the badges, bright on the dark theme.
BAND_HEX = {"High": "#34D399", "Medium": "#FB923C", "Low": "#64748B", "Unknown": "#60A5FA"}
PDF_GROUNDED, VERIFY = "📄 PDF-grounded", "⚠️ Verify manually"

# This project has produced two different CSV shapes across earlier slices
# -- crm_export.py's Title Case columns (demo_leads.csv,
# full_exhibitor_leads.csv) and run_full_exhibitor_list.py's snake_case
# columns (full_real_exhibitor_run.csv, which also adds `source`, not
# present in the older schema). Aliasing both into one canonical shape
# means the dashboard works with either file instead of only the newest.
COLUMN_ALIASES = {
    "company_name": ["company_name", "Company Name"],
    "score": ["score", "Fit Score"],
    "band": ["band", "Fit Band"],
    "fit_reason": ["fit_reason", "Fit Reason"],
    "state": ["state", "State"],
    "country": ["country", "Country"],
    "salesperson": ["salesperson_name", "Assigned Salesperson"],
    "territory": ["territory", "Territory"],
    "source": ["source"],
}


def _find_lead_csvs() -> list[Path]:
    if DEMO_MODE:
        return [DEMO_LEADS]
    if not DATA_DIR.exists():
        return []
    return sorted(DATA_DIR.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)


@st.cache_data(show_spinner="Loading leads...")
def load_leads(csv_path: str) -> pd.DataFrame:
    raw = pd.read_csv(csv_path)
    normalized = pd.DataFrame(index=raw.index)
    for canonical, aliases in COLUMN_ALIASES.items():
        source_col = next((a for a in aliases if a in raw.columns), None)
        normalized[canonical] = raw[source_col] if source_col else pd.NA

    normalized["score"] = pd.to_numeric(normalized["score"], errors="coerce").fillna(0).astype(int)
    normalized["band"] = normalized["band"].fillna("Unknown")
    normalized["company_name"] = normalized["company_name"].fillna("Unknown")

    # A "Web search" source means score_fit only had a generic company-name
    # search to work with (corporate overview text, not a verified source
    # page) -- real, but weaker evidence than a PDF-grounded lead. Flagging
    # it here rather than trusting the score alone; see README's "Known
    # limitations" for the live Collins Aerospace/BAE Systems/Boeing SC
    # example that surfaced this.
    def _confidence(s):
        if pd.isna(s):
            return "Unknown"
        return VERIFY if s == "Web search" else PDF_GROUNDED

    normalized["confidence"] = normalized["source"].apply(_confidence)
    return normalized.sort_values("score", ascending=False).reset_index(drop=True)


def render_lead_dialog(row: pd.Series) -> None:
    badge_color = BAND_BADGE_COLOR.get(row["band"], "gray")
    st.markdown(f":{badge_color}-badge[{row['band']} fit -- score {row['score']}]")

    if row["source"] == "Web search":
        st.warning(
            "Score is directional only -- grounded in a generic company-name "
            "search (corporate overview text), not a verified product/spec "
            "source. Confirm fit manually before treating this as a "
            "qualified lead."
        )

    st.markdown("**:material/psychology: Fit reason**")
    st.write(row["fit_reason"] if pd.notna(row["fit_reason"]) else "Not available")

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("**:material/location_on: Location**")
        location = ", ".join(
            str(v) for v in (row["state"], row["country"]) if pd.notna(v) and str(v).strip()
        )
        st.write(location or "Not found")

        st.markdown("**:material/person: Salesperson**")
        st.write(row["salesperson"] if pd.notna(row["salesperson"]) else "Not assigned")
    with col2:
        st.markdown("**:material/map: Territory**")
        st.write(row["territory"] if pd.notna(row["territory"]) else "Not found")

        if pd.notna(row["source"]):
            st.markdown("**:material/description: Source**")
            st.write(row["source"])


# =============================================================================
# Page layout
# =============================================================================

if DEMO_MODE:
    # The fictional client's brand at the top: the app is shown as Brightline's own tool.
    st.logo(str(BRAND_DIR / "brightline_mark.svg"), size="large")
    st.image(
        str(BRAND_DIR / "brightline_logo.svg"),
        width=330,
        alt="Brightline Sensor Co. (fictional company) logo",
    )
    st.title("Trade-show lead triage", icon=":material/sensors:")
    st.caption(
        ":yellow[**Fictional Plant Automation & Reliability Expo 2026**] · every exhibitor "
        "scored for fit, routed to a rep, and traced to where the score came from."
    )
else:
    st.title("Sales prospecting dashboard", icon=":material/sensors:")
    st.caption(
        "Triaged leads from a trade-show exhibitor list -- fit score, reason, "
        "and where each score was grounded."
    )

if DEMO_MODE:
    st.info(
        "Fictional trade show and fictional client (Brightline Sensor Co., an "
        "industrial-sensor maker). HubSpot and Claude aren't connected in this demo: "
        "these leads are the saved output of the real pipeline, run once on the "
        f"fictional exhibitor PDFs below. [How it works]({README_URL})",
        title="Demo with fictional data",
        icon=":material/science:",
    )
    with st.container(horizontal=True):
        for label, name in DEMO_PDFS:
            st.download_button(
                label,
                data=(DEMO_DIR / name).read_bytes(),
                file_name=name,
                mime="application/pdf",
                icon=":material/download:",
                on_click="ignore",
            )

csv_files = _find_lead_csvs()
if not csv_files:
    st.warning(
        "No lead CSVs found in `data/`. Run `python run_full_exhibitor_list.py` "
        "(needs a real exhibitor PDF -- see the README) to generate one, or "
        "`python generate_sample_data.py` for fictional sample data."
    )
    st.stop()

default_index = next(
    (i for i, p in enumerate(csv_files) if p.name == PREFERRED_FILE), 0
)
if len(csv_files) == 1:
    selected_file = csv_files[0]
    st.caption(f"Lead file: `{selected_file.name}`")
else:
    selected_file = st.selectbox(
        "Lead file", options=csv_files, index=default_index, format_func=lambda p: p.name
    )

leads = load_leads(str(selected_file))
if leads.empty:
    st.warning("This file has no leads.")
    st.stop()

# KPI row: one card per band, each in its band's color
with st.container(horizontal=True):
    st.metric("Total leads", len(leads), icon=":material/groups:", border=True)
    band_counts = leads["band"].value_counts()
    for band in BAND_ORDER:
        st.metric(
            f":{BAND_BADGE_COLOR[band]}[{band} fit]",
            int(band_counts.get(band, 0)),
            icon=BAND_ICON[band],
            border=True,
        )

if leads["source"].notna().any():
    grounded = int((leads["source"].notna() & (leads["source"] != "Web search")).sum())
    st.caption(
        f":material/verified: :green[**{grounded} of {len(leads)}**] leads grounded directly "
        f"from a PDF page, no live search needed; :orange[**{len(leads) - grounded}**] used "
        "live web search."
    )

# Filters and the fit chart side by side
filter_col, chart_col = st.columns([1, 2], border=True)
with filter_col:
    st.markdown("**:material/filter_list: Filters**")
    band_filter = st.pills(
        "Fit band", options=BAND_ORDER, default=BAND_ORDER, selection_mode="multi"
    )
    search = st.text_input(
        "Search company name", placeholder="e.g. pump", icon=":material/search:"
    )

filtered = leads[leads["band"].isin(band_filter or BAND_ORDER)]
if search:
    filtered = filtered[filtered["company_name"].str.contains(search, case=False, na=False)]

with chart_col:
    st.markdown("**:material/bar_chart: Fit distribution**")
    chart_data = filtered["band"].value_counts().reindex(BAND_ORDER).fillna(0).reset_index()
    chart_data.columns = ["band", "count"]
    chart = (
        alt.Chart(chart_data)
        .mark_bar(cornerRadiusTopLeft=6, cornerRadiusTopRight=6)
        .encode(
            x=alt.X("band:N", sort=BAND_ORDER, title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("count:Q", title="Leads", axis=alt.Axis(tickMinStep=1)),
            color=alt.Color(
                "band:N",
                scale=alt.Scale(domain=BAND_ORDER, range=[BAND_HEX[b] for b in BAND_ORDER]),
                legend=None,
            ),
            tooltip=["band", "count"],
        )
        .properties(height=190)
    )
    st.altair_chart(chart, alt="Number of leads in each fit band")

# Leads table: score bars and colored badges. The badge columns are lists (that's
# what MultiselectColumn draws); the plain band/confidence columns stay for logic.
view = filtered.assign(
    band_tag=filtered["band"].map(lambda b: [b]),
    confidence_tag=filtered["confidence"].map(lambda c: [c]),
)
with st.container(border=True):
    st.markdown(f"**:material/table_chart: Leads ({len(filtered)})** · click a row for details")
    selection = st.dataframe(
        view,
        column_config={
            "company_name": st.column_config.TextColumn("Company", width="medium", pinned=True),
            "score": st.column_config.ProgressColumn(
                "Score", min_value=0, max_value=100, format="%d", width="small"
            ),
            "band_tag": st.column_config.MultiselectColumn(
                "Band",
                options=BAND_ORDER,
                color=[BAND_BADGE_COLOR[b] for b in BAND_ORDER],
                width="small",
            ),
            "confidence_tag": st.column_config.MultiselectColumn(
                "Confidence",
                options=[PDF_GROUNDED, VERIFY, "Unknown"],
                color=["green", "orange", "gray"],
                width="small",
            ),
            "fit_reason": st.column_config.TextColumn("Fit reason", width="large"),
            "salesperson": st.column_config.TextColumn("Salesperson", width="small"),
            "territory": st.column_config.TextColumn("Territory", width="small"),
            "source": st.column_config.TextColumn("Source", width="medium"),
        },
        column_order=[
            "company_name",
            "score",
            "band_tag",
            "confidence_tag",
            "fit_reason",
            "salesperson",
            "territory",
            "source",
        ],
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="leads_table",
        alt="Scored leads: company, score, fit band, confidence, reason, rep, territory and source",
    )

if selection.selection.rows:
    row_idx = selection.selection.rows[0]
    row = filtered.iloc[row_idx]

    @st.dialog(str(row["company_name"]), width="large")
    def show_lead_dialog() -> None:
        render_lead_dialog(row)

    show_lead_dialog()
