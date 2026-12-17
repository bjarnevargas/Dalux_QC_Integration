"""
Quality Control dashboard for data imported from Dalux Excel exports.
Run: streamlit run dashboard.py
"""

import json
import sqlite3
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from qc_config import load_config, area_lookup

CFG = load_config()
DB_PATH = Path(CFG.get("db_path", "qc.db"))
AREAS = area_lookup(CFG)
REC_LABEL = CFG.get("records_label", "Records")
REC_COLORS: dict[str, str] = CFG.get("records_values", {})
REC_DONE = CFG.get("records_done_value", "YES")
SHOWN_TYPES = [rt for rt in CFG["record_types"] if rt.get("show", True)]
CHECKLIST_TYPES = [rt for rt in SHOWN_TYPES if rt["kind"] == "checklist"]

st.set_page_config(
    page_title="Quality Control Dashboard",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Default Dalux status names → colours
STATUS_COLORS: dict[str, str] = {
    "Approved":            "#2E7D32",
    "Approved, follow-up": "#81C784",
    "Archived":            "#9E9E9E",
    "Awaiting approval":   "#4FC3F7",
    "Discontinued":        "#7B1FA2",
    "New":                 "#1565C0",
    "Ongoing":             "#F57C00",
    "Rejected":            "#EF5350",
    "Rejected, closed":    "#B71C1C",
    "Completed":           "#2E7D32",
    "Started":             "#F57C00",
    "Closed":              "#9E9E9E",
    "Inbox":               "#1565C0",
    "In progress":         "#F57C00",
}
ACTIVE_STATUSES = {"Ongoing", "New", "Awaiting approval", "Started", "In progress", "Inbox"}
CLOSED_STATUSES = {"Closed", "Completed", "Approved", "Archived"}
NO_DATA = "(No data)"
NO_AREA = "(No area)"


def light(hex_color: str, amount: float = 0.85) -> str:
    """Blend a colour towards white (for table cell backgrounds)."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    r, g, b = (int(c + (255 - c) * amount) for c in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


# ── DB ────────────────────────────────────────────────────────────────────────

@st.cache_resource
def get_conn() -> sqlite3.Connection:
    if not DB_PATH.exists():
        st.error(f"{DB_PATH} not found. Run `python qc_import.py` first.")
        st.stop()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def q(sql: str, params: tuple = ()) -> pd.DataFrame:
    try:
        return pd.read_sql_query(sql, get_conn(), params=params)
    except Exception as e:
        st.warning(f"Query error: {e}")
        return pd.DataFrame()


def last_import() -> tuple[str, int]:
    try:
        r = get_conn().execute(
            "SELECT MAX(imported_at), COUNT(DISTINCT file) FROM import_log"
        ).fetchone()
        return (r[0] or "—")[:16].replace("T", " "), r[1] or 0
    except Exception:
        return "—", 0


def to_canon(val) -> str:
    if not val or not isinstance(val, str):
        return ""
    return AREAS.get(val.strip().lower(), "")


def resolve_area(df: pd.DataFrame) -> pd.DataFrame:
    """Area priority: form Area field → second form field → system area field."""
    def canon(col):
        return df[col].fillna("").apply(to_canon).replace("", None)
    form, form2, system = canon("area_form"), canon("area_form_2"), canon("area_system")
    df["_area"] = form.combine_first(form2).combine_first(system).fillna(NO_AREA)
    df["_area_source"] = "system"
    df.loc[form2.notna() & form.isna(), "_area_source"] = "form_2"
    df.loc[form.notna(), "_area_source"] = "form"
    df.loc[df["_area"] == NO_AREA, "_area_source"] = "none"
    return df


def color_scale(values: list[str], palette: dict[str, str]) -> alt.Scale:
    domain = [v for v in palette if v in values] + [v for v in values if v not in palette]
    return alt.Scale(domain=domain, range=[palette.get(v, "#BDBDBD") for v in domain])


# ── Header ────────────────────────────────────────────────────────────────────

c_title, c_refresh = st.columns([6, 1])
with c_title:
    st.title(f"🏗️ Quality Control Dashboard — {CFG.get('project_name', '')}".rstrip(" —"))
with c_refresh:
    upd, n_files = last_import()
    st.caption(f"Last import: {upd}\nFiles: {n_files}")
    if st.button("🔄 Refresh", width="stretch"):
        st.cache_resource.clear()
        st.rerun()

tab_progress, tab_table = st.tabs(["📊 Progress", "📋 Checklist table"])


# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — PROGRESS
# ══════════════════════════════════════════════════════════════════════════════

with tab_progress:

    labels = [rt["label"] for rt in SHOWN_TYPES]
    label = st.radio("Record type", labels, index=0, horizontal=True,
                     label_visibility="collapsed", key="progress_type")
    rt = next(r for r in SHOWN_TYPES if r["label"] == label)
    is_checklist = rt["kind"] == "checklist"
    done_status = rt.get("done_status", "Completed")

    df_base = q("SELECT * FROM records WHERE type = ?", (rt["type"],))

    if df_base.empty:
        st.info(f"No {label} data. Export the list from Dalux and run `python qc_import.py`.")
    else:
        df_base = resolve_area(df_base)

        # ── Filters ───────────────────────────────────────────────────────────
        fc1, fc2 = st.columns(2)
        all_areas = sorted(a for a in df_base["_area"].unique() if a != NO_AREA)
        with fc1:
            area_sel = st.multiselect("Areas", options=all_areas, default=[],
                                      placeholder="All areas", key="progress_areas")
        wf_sel = []
        if is_checklist:
            all_wf = sorted(w for w in df_base["workflow"].dropna().unique() if w)
            with fc2:
                wf_sel = st.multiselect("Workflow", options=all_wf, default=[],
                                        placeholder="All workflows", key="progress_wf")

        df = df_base.copy()
        if area_sel:
            df = df[df["_area"].isin(area_sel)]
        if wf_sel:
            df = df[df["workflow"].isin(wf_sel)]

        # ── Metrics ───────────────────────────────────────────────────────────
        total = len(df)
        done = int((df["status"] == done_status).sum())
        active = int(df["status"].isin(ACTIVE_STATUSES).sum())

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Total records", f"{total:,}")
        m2.metric(f"% {done_status}", f"{done / total * 100:.1f}%" if total else "—", f"{done:,} records")
        m3.metric("Active", f"{active:,}", "Ongoing + New + Awaiting")
        has_rec = is_checklist and df["records_status"].fillna("").ne("").any()
        if has_rec:
            rec_done = int((df["records_status"] == REC_DONE).sum())
            rec_total = int(df["records_status"].fillna("").ne("").sum())
            m4.metric(f"{REC_LABEL} = {REC_DONE}", f"{rec_done:,} / {rec_total:,}",
                      f"{rec_done / rec_total * 100:.1f}%" if rec_total else "0%")
        else:
            m4.metric("Closed", f"{int(df['status'].isin(CLOSED_STATUSES).sum()):,}")

        # ── Chart 1: records by area, coloured by status ──────────────────────
        df_chart = df.groupby(["_area", "status"]).size().reset_index(name="n")
        totals = df_chart.groupby("_area")["n"].sum().sort_values(ascending=False)
        area_order = [a for a in totals.index if a != NO_AREA] + ([NO_AREA] if NO_AREA in totals.index else [])

        chart1 = (
            alt.Chart(df_chart).mark_bar()
            .encode(
                x=alt.X("_area:N", sort=area_order, title="Area",
                        axis=alt.Axis(labelAngle=-30, labelLimit=200)),
                y=alt.Y("n:Q", title="Records"),
                color=alt.Color("status:N",
                                scale=color_scale(df_chart["status"].dropna().unique().tolist(), STATUS_COLORS),
                                legend=alt.Legend(title="Status", orient="right")),
                tooltip=[alt.Tooltip("_area:N", title="Area"),
                         alt.Tooltip("status:N", title="Status"),
                         alt.Tooltip("n:Q", title="Records")],
            )
            .properties(height=380, title=f"{label} by area — {total:,} records")
        )
        totals_df = totals.reset_index()
        totals_df.columns = ["_area", "n"]
        text1 = (
            alt.Chart(totals_df).mark_text(dy=-6, fontSize=11, fontWeight="bold", color="#333")
            .encode(x=alt.X("_area:N", sort=area_order), y=alt.Y("n:Q", stack=True), text=alt.Text("n:Q"))
        )
        st.altair_chart(chart1 + text1, width="stretch")

        no_area_n = int((df["_area"] == NO_AREA).sum())
        if no_area_n:
            st.caption(f"ℹ️ **{no_area_n:,}** ({no_area_n / total * 100:.0f}%) without a recognised area — "
                       "see *Area normalisation* below.")

        # ── Chart 2: records status by workflow (checklists only) ─────────────
        if has_rec:
            st.divider()
            c_area, _ = st.columns([1, 2])
            with c_area:
                area_rec = st.selectbox(f"Area ({REC_LABEL} chart)", ["All areas"] + all_areas, key="rec_area")
            df_rec = df if area_rec == "All areas" else df[df["_area"] == area_rec]
            df_rec = df_rec.assign(rec_label=df_rec["records_status"].fillna("").replace("", NO_DATA))
            df_rec_chart = df_rec.groupby(["workflow", "rec_label"]).size().reset_index(name="n")
            wf_totals = df_rec_chart.groupby("workflow")["n"].sum().sort_values(ascending=False)
            wf_order = wf_totals.index.tolist()

            chart2 = (
                alt.Chart(df_rec_chart).mark_bar()
                .encode(
                    x=alt.X("workflow:N", sort=wf_order, title="Workflow",
                            axis=alt.Axis(labelAngle=-35, labelLimit=220)),
                    y=alt.Y("n:Q", title="Records"),
                    color=alt.Color("rec_label:N",
                                    scale=color_scale(df_rec_chart["rec_label"].unique().tolist(),
                                                      {**REC_COLORS, NO_DATA: "#E0E0E0"}),
                                    legend=alt.Legend(title=f"{REC_LABEL} status", orient="right")),
                    tooltip=[alt.Tooltip("workflow:N", title="Workflow"),
                             alt.Tooltip("rec_label:N", title=f"{REC_LABEL} status"),
                             alt.Tooltip("n:Q", title="Records")],
                )
                .properties(height=360, title=f"{REC_LABEL} status by workflow — {area_rec}")
            )
            wf_totals_df = wf_totals.reset_index()
            wf_totals_df.columns = ["workflow", "n"]
            text2 = (
                alt.Chart(wf_totals_df).mark_text(dy=-6, fontSize=10, fontWeight="bold", color="#333")
                .encode(x=alt.X("workflow:N", sort=wf_order), y=alt.Y("n:Q", stack=True), text=alt.Text("n:Q"))
            )
            st.altair_chart(chart2 + text2, width="stretch")

        # ── Summary table by area ─────────────────────────────────────────────
        with st.expander("📊 Summary table by area"):
            pivot = df.groupby(["_area", "status"]).size().unstack(fill_value=0).reset_index()
            pivot.columns.name = None
            pivot = pivot.rename(columns={"_area": "Area"})
            pivot["TOTAL"] = pivot.drop(columns=["Area"]).sum(axis=1)
            pivot = pivot.sort_values("TOTAL", ascending=False)
            if done_status in pivot.columns:
                pivot["% done"] = (pivot[done_status] / pivot["TOTAL"] * 100).round(1).astype(str) + "%"
            st.dataframe(pivot, width="stretch", hide_index=True)

        # ── Area normalisation panel ──────────────────────────────────────────
        with st.expander("ℹ️ Area normalisation — how areas are resolved"):
            cols = CFG["columns"]
            st.markdown(f"""
Area text is entered in different fields and spelled in different ways, so each record is
mapped to one canonical area code defined in `config.json` → `areas`.

**Resolution priority:**
1. Form area field ({", ".join(f"`{c}`" for c in cols.get("area_form", []))}) ← **primary**
2. Second form area field ({", ".join(f"`{c}`" for c in cols.get("area_form_2", []))})
3. System area field ({", ".join(f"`{c}`" for c in cols.get("area_system", []))}) ← last resort
4. `{NO_AREA}` — if all three are blank or not in the mapping

**Records per source (current filter):**
""")
            src = (df["_area_source"]
                   .map({"form": "Form area field", "form_2": "Second form field",
                         "system": "System area field", "none": "No area"})
                   .value_counts().rename_axis("Source").reset_index(name="Records"))
            st.dataframe(src, hide_index=True)

            st.markdown("**Raw variants → canonical area:**")
            st.dataframe(pd.DataFrame([
                {"Canonical area": canon, "Raw variants (case-insensitive)": ", ".join(variants)}
                for canon, variants in sorted(CFG.get("areas", {}).items())
            ]), hide_index=True, width="stretch")

            unmapped = (df_base.loc[df_base["_area"] == NO_AREA, ["area_form", "area_form_2", "area_system"]]
                        .stack().loc[lambda s: s.fillna("") != ""].value_counts().head(30))
            if not unmapped.empty:
                st.markdown("**Most frequent unmapped values** (add them to `areas` in config.json):")
                st.dataframe(unmapped.rename_axis("Value").reset_index(name="Records"), hide_index=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — CHECKLIST TABLE
# ══════════════════════════════════════════════════════════════════════════════

with tab_table:

    if not CHECKLIST_TYPES:
        st.info("No checklist record types configured.")
        st.stop()

    t0, f1, f2, f3, f4 = st.columns(5)
    with t0:
        t_label = st.selectbox("Type", [rt["label"] for rt in CHECKLIST_TYPES], key="t_type")
    t_type = next(rt["type"] for rt in CHECKLIST_TYPES if rt["label"] == t_label)

    df_t = q("SELECT * FROM records WHERE type = ? ORDER BY number", (t_type,))
    if df_t.empty:
        st.info(f"No {t_label} data yet.")
        st.stop()
    df_t = resolve_area(df_t)

    with f1:
        area_t = st.selectbox("Area", ["All"] + sorted(a for a in df_t["_area"].unique() if a != NO_AREA),
                              key="t_area")
    with f2:
        wf_t = st.selectbox("Workflow", ["All"] + sorted(w for w in df_t["workflow"].dropna().unique() if w),
                            key="t_wf")
    with f3:
        st_t = st.selectbox("Status", ["All"] + sorted(s for s in df_t["status"].dropna().unique() if s),
                            key="t_status")
    with f4:
        rec_t = st.selectbox(REC_LABEL, ["All"] + list(REC_COLORS) + [NO_DATA], key="t_rec")

    search_t = st.text_input("🔍 Search (number, reference, area, workflow...)", key="t_search")

    if area_t != "All":
        df_t = df_t[df_t["_area"] == area_t]
    if wf_t != "All":
        df_t = df_t[df_t["workflow"] == wf_t]
    if st_t != "All":
        df_t = df_t[df_t["status"] == st_t]
    if rec_t == NO_DATA:
        df_t = df_t[df_t["records_status"].fillna("") == ""]
    elif rec_t != "All":
        df_t = df_t[df_t["records_status"].fillna("") == rec_t]
    if search_t.strip():
        s = search_t.strip().lower()
        mask = pd.Series(False, index=df_t.index)
        for col in ["number", "_area", "workflow", "reference", "works_performed_by", "created_by"]:
            mask |= df_t[col].fillna("").str.lower().str.contains(s, regex=False)
        df_t = df_t[mask]

    # ── Records-status metrics (react to filters) ─────────────────────────────
    total_f = len(df_t)
    rec_counts = df_t["records_status"].fillna("").value_counts()
    metric_vals = list(REC_COLORS)[:4]
    mcols = st.columns(len(metric_vals) + 2)
    mcols[0].metric(f"Total {t_label}", f"{total_f:,}")
    for i, v in enumerate(metric_vals, start=1):
        n = int(rec_counts.get(v, 0))
        mcols[i].metric(f"{REC_LABEL} {v}", f"{n:,}", f"{n / total_f * 100:.1f}%" if total_f and v == REC_DONE else None)
    mcols[-1].metric(f"No {REC_LABEL} data", f"{int(rec_counts.get('', 0)):,}")

    st.divider()

    # ── Table ─────────────────────────────────────────────────────────────────
    show_cols = ["number", "_area", "workflow", "status", "records_status", "records_comment",
                 "reference", "works_performed_by", "linked_tasks", "created_by", "created_date"]
    df_display = df_t[show_cols].fillna("").copy()

    def style_row(row):
        styles = [""] * len(row)
        for i, col in enumerate(row.index):
            val = str(row[col]).strip()
            if col == "records_status" and val in REC_COLORS:
                c = REC_COLORS[val]
                styles[i] = f"background-color: {light(c)}; color: {c}; font-weight: 600"
            elif val == "":
                styles[i] = "background-color: #fafafa; color: #BDBDBD"
        return styles

    st.caption(f"**{len(df_display):,}** records — grey cells are empty in the export")
    st.dataframe(
        df_display.style.apply(style_row, axis=1),
        width="stretch",
        hide_index=True,
        height=560,
        column_config={
            "number":             st.column_config.TextColumn("No.", width=140),
            "_area":              st.column_config.TextColumn("Area", width=130),
            "workflow":           st.column_config.TextColumn("Workflow", width=210),
            "status":             st.column_config.TextColumn("Status", width=120),
            "records_status":     st.column_config.TextColumn(REC_LABEL, width=110),
            "records_comment":    st.column_config.TextColumn(f"{REC_LABEL} comment", width=200),
            "reference":          st.column_config.TextColumn("Reference", width=220),
            "works_performed_by": st.column_config.TextColumn("Works performed by", width=180),
            "linked_tasks":       st.column_config.TextColumn("Tasks", width=60),
            "created_by":         st.column_config.TextColumn("Created by", width=160),
            "created_date":       st.column_config.TextColumn("Created", width=130),
        },
    )

    # ── Reference field panel ─────────────────────────────────────────────────
    with st.expander("ℹ️ Reference field — which column it comes from per workflow"):
        st.markdown(
            "Different workflows (and versions of the same form) store the reference in different "
            "columns. The importer takes the first non-empty column listed in `config.json` → "
            "`columns.reference`; this table shows which one was used."
        )
        ref = (df_t[df_t["reference_source"].fillna("") != ""]
               .groupby("workflow")["reference_source"]
               .agg(lambda s: ", ".join(sorted(set(s))))
               .reset_index()
               .rename(columns={"workflow": "Workflow", "reference_source": "Reference column(s)"}))
        if ref.empty:
            st.caption("No reference data in the current selection.")
        else:
            st.dataframe(ref, hide_index=True, width="stretch")
