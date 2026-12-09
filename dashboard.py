"""
Dashboard Dalux — Quality Control
Run: py -m streamlit run dashboard.py
"""

import sqlite3
import json
import re
from pathlib import Path

import streamlit as st
import pandas as pd
import altair as alt

DB_PATH = Path("dalux.db")

st.set_page_config(
    page_title="Dalux — Quality Control Dashboard",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Dalux colors ─────────────────────────────────────────────────────────────

DALUX_COLORS: dict[str, str] = {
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

D1_COLORS: dict[str, str] = {
    "YES":              "#2E7D32",
    "On-going":         "#F57C00",
    "Documentation":    "#1565C0",
    "F-Issue / NCR":    "#EF5350",
    "N/A":              "#9E9E9E",
    "No":               "#B71C1C",
    "(No data)":        "#E0E0E0",
}

D1_CELL_BG: dict[str, str] = {
    "YES":             "#e8f5e9",
    "On-going":        "#fff3e0",
    "Documentation":   "#e3f2fd",
    "F-Issue / NCR":   "#ffebee",
}
D1_CELL_FG: dict[str, str] = {
    "YES":             "#2E7D32",
    "On-going":        "#E65100",
    "Documentation":   "#0D47A1",
    "F-Issue / NCR":   "#C62828",
}

# ── DB ────────────────────────────────────────────────────────────────────────

@st.cache_resource
def get_conn() -> sqlite3.Connection:
    if not DB_PATH.exists():
        st.error(f"{DB_PATH} not found. Run `py dalux_sync.py all` first.")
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


def last_update() -> str:
    try:
        r = get_conn().execute(
            "SELECT MAX(finished_at) FROM scrape_log WHERE finished_at IS NOT NULL"
        ).fetchone()
        return (r[0] or "—")[:16]
    except Exception:
        return "—"


def last_scrape_duration() -> str:
    try:
        r = get_conn().execute("""
            SELECT started_at, finished_at FROM scrape_log
            WHERE finished_at IS NOT NULL
            ORDER BY finished_at DESC LIMIT 1
        """).fetchone()
        if not r or not r[0] or not r[1]:
            return ""
        from datetime import datetime
        fmt = "%Y-%m-%dT%H:%M:%S.%f"
        def parse(s):
            for f in [fmt, fmt[:-3], "%Y-%m-%d %H:%M:%S"]:
                try: return datetime.strptime(s[:26], f)
                except: pass
        s, e = parse(r[0]), parse(r[1])
        if s and e:
            secs = int((e - s).total_seconds())
            return f"{secs//3600}h {(secs%3600)//60}m" if secs >= 3600 else f"{secs//60}m {secs%60}s"
        return ""
    except Exception:
        return ""


def count_attachments(att_json: str) -> int:
    if not att_json:
        return 0
    try:
        return len(json.loads(att_json))
    except Exception:
        return 0


# ── Area canon map ────────────────────────────────────────────────────────────
NO_AREA = "(No area)"

AREA_CANON: dict[str, str] = {
    "area 1 - kolltveit":              "01_Kolltveit",
    "area 2 - kolltveit tunnel":       "02_Kolltveit_tunnel",
    "area 3 - bildøy":                 "03_Bildøyna",
    "area 4 - straume tunnel":         "04_Straume_tunnel",
    "area 5 - straume":                "05_Straume",
    "area 6 - knarrvika tunnel":       "06_Knarrvika_tunnel",
    "area 7 - knarrvika":              "07_Knarrvika",
    "area 8 - nsb":                    "08_NSB",
    "area 9 - drotningsvik":           "09_Drotningsvik",
    "area 10 - drogtningsvik tunnel":  "10_Drotningsvik_tunnel",
    "area 10 - drotningsvik tunnel":   "10_Drotningsvik_tunnel",
    "area 11 - storavatnet":           "11_Storavatnet",
    "01_kolltveit":                    "01_Kolltveit",
    "01_kolltvet dayzone":             "01_Kolltveit",
    "02_kolltveit tunnel":             "02_Kolltveit_tunnel",
    "03_bildøyna":                     "03_Bildøyna",
    "03_bildøyna dayzone":             "03_Bildøyna",
    "04_straume tunnel":               "04_Straume_tunnel",
    "05_straume":                      "05_Straume",
    "05_straume dayzone":              "05_Straume",
    "06_knarrvika tunnel":             "06_Knarrvika_tunnel",
    "06_arefjord tunnel":              "06_Knarrvika_tunnel",
    "07_knarrvika":                    "07_Knarrvika",
    "07_knarrvika dayzone":            "07_Knarrvika",
    "08_nsb":                          "08_NSB",
    "09_drotningsvik":                 "09_Drotningsvik",
    "10_drotningsvik tunnel":          "10_Drotningsvik_tunnel",
    "11_storavatnet":                  "11_Storavatnet",
}

# Reverse: canonical → list of raw variants
AREA_VARIANTS: dict[str, list[str]] = {}
for raw, canon in AREA_CANON.items():
    AREA_VARIANTS.setdefault(canon, []).append(raw)


def to_canon(val: str) -> str:
    if not val or not isinstance(val, str):
        return ""
    return AREA_CANON.get(val.strip().lower(), "")


# ── Header ────────────────────────────────────────────────────────────────────

c_title, c_refresh = st.columns([6, 1])
with c_title:
    st.title("🏗️ Quality Control Dashboard")
with c_refresh:
    upd = last_update()
    dur = last_scrape_duration()
    st.caption(f"Updated: {upd}" + (f"\nDuration: {dur}" if dur else ""))
    if st.button("🔄 Refresh", use_container_width=True):
        st.cache_resource.clear()
        st.rerun()

tab_avance, tab_qic_tabla = st.tabs(["📊 Progress", "📋 QIC Table"])


# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — PROGRESS
# ══════════════════════════════════════════════════════════════════════════════

with tab_avance:

    rec_type = st.radio(
        "Record type",
        ["QICs", "WIRs", "MIRs", "Q-Tasks", "F-Issues"],
        index=0,
        horizontal=True,
        label_visibility="collapsed",
        key="avance_type",
    )

    # ── Load base data ────────────────────────────────────────────────────────
    if rec_type == "QICs":
        df_base = q("""
            SELECT number, area_usuario, area2, sotralink_area, workflow, status,
                   d1_status, linked_tasks_count, raw_text
            FROM checklists WHERE type='QIC'
        """)
        done_status = "Completed"
    elif rec_type == "WIRs":
        df_base = q("""
            SELECT number, sotralink_area AS area_usuario, sotralink_area, workflow, status
            FROM tasks WHERE type='WIR'
        """)
        done_status = "Approved"
    elif rec_type == "MIRs":
        df_base = q("""
            SELECT number, area_usuario, sotralink_area, workflow, status, raw_text
            FROM checklists WHERE type='MIR'
        """)
        done_status = "Completed"
    elif rec_type == "Q-Tasks":
        df_base = q("""
            SELECT number, sotralink_area AS area_usuario, sotralink_area, workflow, status
            FROM tasks WHERE type='Q-TA'
        """)
        done_status = "Approved"
    else:
        df_base = q("""
            SELECT number, sotralink_area AS area_usuario, sotralink_area, workflow, status
            FROM tasks WHERE type='F-Issue'
        """)
        done_status = "Approved"

    if df_base.empty:
        st.info(f"No {rec_type} data. Run dalux_sync.py first.")
        st.stop()

    usu = df_base["area_usuario"].fillna("").apply(to_canon).replace("", None) \
        if "area_usuario" in df_base.columns else pd.Series([None] * len(df_base))
    a2  = df_base["area2"].fillna("").apply(to_canon).replace("", None) \
        if "area2" in df_base.columns else pd.Series([None] * len(df_base))
    sol = df_base["sotralink_area"].fillna("").apply(to_canon).replace("", None) \
        if "sotralink_area" in df_base.columns else pd.Series([None] * len(df_base))

    # Priority: Area (form field) → Area2 → SotraLink Area (1-11)
    df_base["_area"]        = usu.combine_first(a2).combine_first(sol).fillna(NO_AREA)
    df_base["_area_source"] = "sotralink"
    df_base.loc[a2.notna() & usu.isna(), "_area_source"] = "area2"
    df_base.loc[usu.notna(), "_area_source"] = "form_values"

    # ── Filters ───────────────────────────────────────────────────────────────
    fc1, fc2 = st.columns(2)
    all_areas = sorted([a for a in df_base["_area"].dropna().unique() if a != NO_AREA])
    with fc1:
        area_sel = st.multiselect("Areas", options=all_areas, default=[],
                                  placeholder="All areas", key="avance_areas")
    wf_sel = []
    if rec_type in ("QICs", "MIRs"):
        all_wf = sorted(df_base["workflow"].dropna().unique().tolist())
        with fc2:
            wf_sel = st.multiselect("Workflow", options=all_wf, default=[],
                                    placeholder="All workflows", key="avance_wf")

    df_filtered = df_base.copy()
    if area_sel:
        df_filtered = df_filtered[df_filtered["_area"].isin(area_sel)]
    if wf_sel:
        df_filtered = df_filtered[df_filtered["workflow"].isin(wf_sel)]

    # ── Metrics ───────────────────────────────────────────────────────────────
    total    = len(df_filtered)
    done     = int((df_filtered["status"] == done_status).sum())
    pct_done = f"{done/total*100:.1f}%" if total else "—"
    active_statuses = {"Ongoing", "New", "Awaiting approval", "Started", "In progress", "Inbox"}
    active   = int(df_filtered["status"].isin(active_statuses).sum())

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total records", f"{total:,}")
    m2.metric(f"% {done_status}", pct_done, f"{done:,} records")
    m3.metric("Active", f"{active:,}", "Ongoing + New + Awaiting")

    if rec_type == "QICs" and "d1_status" in df_filtered.columns:
        d1_yes   = int((df_filtered["d1_status"] == "YES").sum())
        d1_total = int(df_filtered["d1_status"].notna().sum())
        pct_d1   = f"{d1_yes/d1_total*100:.1f}%" if d1_total else "0%"
        m4.metric("D1 = YES", f"{d1_yes:,} / {d1_total:,}", pct_d1)
    else:
        closed = int(df_filtered["status"].isin({"Closed","Completed","Approved","Archived"}).sum())
        m4.metric("Closed", f"{closed:,}")

    # ── Chart 1: records by area (status colors) ──────────────────────────────
    df_chart = (
        df_filtered
        .groupby(["_area", "status"])
        .size()
        .reset_index(name="n")
    )
    totals_by_area = df_chart.groupby("_area")["n"].sum().sort_values(ascending=False)
    area_order = [a for a in totals_by_area.index if a != NO_AREA]
    if NO_AREA in totals_by_area.index:
        area_order.append(NO_AREA)

    all_statuses  = df_chart["status"].dropna().unique().tolist()
    color_domain  = [s for s in DALUX_COLORS if s in all_statuses] + \
                    [s for s in all_statuses if s not in DALUX_COLORS]
    color_range   = [DALUX_COLORS.get(s, "#BDBDBD") for s in color_domain]

    chart1 = (
        alt.Chart(df_chart).mark_bar()
        .encode(
            x=alt.X("_area:N", sort=area_order, title="Area",
                    axis=alt.Axis(labelAngle=-30, labelLimit=200)),
            y=alt.Y("n:Q", title="Records"),
            color=alt.Color("status:N",
                            scale=alt.Scale(domain=color_domain, range=color_range),
                            legend=alt.Legend(title="Status", orient="right")),
            tooltip=[alt.Tooltip("_area:N", title="Area"),
                     alt.Tooltip("status:N", title="Status"),
                     alt.Tooltip("n:Q",      title="Records")],
        )
        .properties(height=380, title=f"{rec_type} by area — {total:,} records")
    )
    totals_df = totals_by_area.reset_index()
    totals_df.columns = ["_area", "n"]
    text1 = (
        alt.Chart(totals_df).mark_text(dy=-6, fontSize=11, fontWeight="bold", color="#333")
        .encode(x=alt.X("_area:N", sort=area_order),
                y=alt.Y("n:Q", stack=True),
                text=alt.Text("n:Q"))
    )
    st.altair_chart(chart1 + text1, use_container_width=True)

    # Area coverage notes
    from_form  = int((df_filtered["_area_source"] == "form_values").sum()) if "_area_source" in df_filtered.columns else 0
    sin_area_n = int((df_filtered["_area"] == NO_AREA).sum())
    notes = []
    if from_form > 0:
        notes.append(f"**{from_form:,}** area(s) resolved from form field (SotraLink empty)")
    if sin_area_n > 0:
        pct_sin = sin_area_n / total * 100
        notes.append(
            f"**{sin_area_n:,}** ({pct_sin:.0f}%) without area — "
            "resolved from: SotraLink Area → Area field → Area2 field; "
            "empty if all three are blank"
        )
    if notes:
        st.caption("ℹ️ " + "  |  ".join(notes))

    # ── Chart 2: D1 status by workflow (QICs only) ────────────────────────────
    if rec_type == "QICs" and "d1_status" in df_filtered.columns:
        st.divider()

        c_area_d1, _ = st.columns([1, 2])
        with c_area_d1:
            area_opts_d1 = ["All areas"] + all_areas
            area_d1 = st.selectbox("Area (D1 chart)", area_opts_d1, key="d1_area_sel")

        df_d1 = df_filtered.copy()
        if area_d1 != "All areas":
            df_d1 = df_d1[df_d1["_area"] == area_d1]

        df_d1["d1_label"] = df_d1["d1_status"].fillna("(No data)").replace("", "(No data)")

        df_d1_chart = (
            df_d1
            .groupby(["workflow", "d1_label"])
            .size()
            .reset_index(name="n")
        )
        wf_totals = df_d1_chart.groupby("workflow")["n"].sum().sort_values(ascending=False)
        wf_order  = wf_totals.index.tolist()

        d1_vals       = df_d1_chart["d1_label"].unique().tolist()
        d1_domain     = [v for v in D1_COLORS if v in d1_vals] + \
                        [v for v in d1_vals if v not in D1_COLORS]
        d1_range      = [D1_COLORS.get(v, "#BDBDBD") for v in d1_domain]

        chart2 = (
            alt.Chart(df_d1_chart).mark_bar()
            .encode(
                x=alt.X("workflow:N", sort=wf_order, title="Workflow",
                        axis=alt.Axis(labelAngle=-35, labelLimit=220)),
                y=alt.Y("n:Q", title="Records"),
                color=alt.Color("d1_label:N",
                                scale=alt.Scale(domain=d1_domain, range=d1_range),
                                legend=alt.Legend(title="D1 Status", orient="right")),
                tooltip=[alt.Tooltip("workflow:N",  title="Workflow"),
                         alt.Tooltip("d1_label:N",  title="D1 Status"),
                         alt.Tooltip("n:Q",         title="Records")],
            )
            .properties(
                height=360,
                title=f"D1 status by workflow — {area_d1}",
            )
        )
        wf_totals_df = wf_totals.reset_index()
        wf_totals_df.columns = ["workflow", "n"]
        text2 = (
            alt.Chart(wf_totals_df).mark_text(dy=-6, fontSize=10, fontWeight="bold", color="#333")
            .encode(x=alt.X("workflow:N", sort=wf_order),
                    y=alt.Y("n:Q", stack=True),
                    text=alt.Text("n:Q"))
        )
        st.altair_chart(chart2 + text2, use_container_width=True)

    # ── Summary table by area ─────────────────────────────────────────────────
    with st.expander("📊 Summary table by area"):
        pivot = (
            df_filtered
            .groupby(["_area", "status"])
            .size()
            .unstack(fill_value=0)
            .reset_index()
        )
        pivot.columns.name = None
        pivot = pivot.rename(columns={"_area": "Area"})
        pivot["TOTAL"] = pivot.drop(columns=["Area"]).sum(axis=1)
        pivot = pivot.sort_values("TOTAL", ascending=False)
        if done_status in pivot.columns:
            pivot["% done"] = (pivot[done_status] / pivot["TOTAL"] * 100).round(1).astype(str) + "%"
        st.dataframe(pivot, use_container_width=True, hide_index=True)

    # ── Area normalization panel ──────────────────────────────────────────────
    with st.expander("ℹ️ Area normalization — how areas are resolved"):
        st.markdown("""
**What is the canonical area?**
Each record is assigned to one of 11 canonical area codes (01_Kolltveit … 11_Storavatnet).
These codes are derived by normalizing the raw area text stored in the database.

**Resolution priority:**
1. `area_usuario` — filled manually by the engineer in the form (**Area** field) ← **primary**
2. `area2` — secondary form field (**Area2** column in Excel export)
3. `sotralink_area` — filled automatically by the Dalux system (**SotraLink Area 1-11**) ← last resort
4. `(No area)` — if all three sources are blank or not mappable

**Records per source (current filter):**
""")
        src_counts = df_filtered["_area_source"].value_counts().rename({
            "sotralink": "SotraLink field",
            "form_values": "Form Area field",
            "": "No area"
        })
        st.dataframe(src_counts.reset_index().rename(columns={"index": "Source", "_area_source": "Records"}),
                     hide_index=True, use_container_width=False)

        st.markdown("**Raw variants → canonical area:**")
        rows_var = []
        for canon, variants in sorted(AREA_VARIANTS.items()):
            rows_var.append({"Canonical area": canon, "Raw variants (case-insensitive)": ", ".join(variants)})
        st.dataframe(pd.DataFrame(rows_var), hide_index=True, use_container_width=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — QIC TABLE
# ══════════════════════════════════════════════════════════════════════════════

with tab_qic_tabla:

    # ── Filters ───────────────────────────────────────────────────────────────
    f1, f2, f3, f4 = st.columns(4)

    with f1:
        df_areas_t = q("SELECT area_usuario, area2, sotralink_area FROM checklists WHERE type='QIC'")
        usu_t = df_areas_t["area_usuario"].fillna("").apply(to_canon).replace("", None)
        a2_t  = df_areas_t["area2"].fillna("").apply(to_canon).replace("", None) \
            if "area2" in df_areas_t.columns else pd.Series([None]*len(df_areas_t))
        sol_t = df_areas_t["sotralink_area"].fillna("").apply(to_canon).replace("", None)
        canon_areas = usu_t.combine_first(a2_t).combine_first(sol_t).dropna().unique()
        area_opts_t = ["All"] + sorted([a for a in canon_areas if a])
        area_t = st.selectbox("Area", area_opts_t, key="t_area")

    with f2:
        wf_opts_t = ["All"] + q(
            "SELECT DISTINCT workflow FROM checklists "
            "WHERE type='QIC' AND workflow IS NOT NULL AND workflow != '' ORDER BY workflow"
        )["workflow"].tolist()
        wf_t = st.selectbox("Workflow", wf_opts_t, key="t_wf")

    with f3:
        st_opts_t = ["All"] + q(
            "SELECT DISTINCT status FROM checklists WHERE type='QIC' AND status != '' ORDER BY status"
        )["status"].tolist()
        st_t = st.selectbox("Status", st_opts_t, key="t_status")

    with f4:
        d1_opts_t = ["All", "YES", "On-going", "Documentation", "F-Issue / NCR", "N/A", "— No data —"]
        d1_t = st.selectbox("D1", d1_opts_t, key="t_d1")

    search_t = st.text_input("🔍 Search (number, reference, area, workflow...)", key="t_search")

    # ── Query ─────────────────────────────────────────────────────────────────
    df_t = q("""
        SELECT number, area_usuario, area2, sotralink_area, workflow, status,
               d1_status, d1_comment, reference, works_performed_by,
               linked_tasks_count, created_by, created_date, attachments, detail_url
        FROM checklists WHERE type='QIC' ORDER BY number
    """)

    sol_t2 = df_t["sotralink_area"].fillna("").apply(to_canon).replace("", None)
    usu_t2 = df_t["area_usuario"].fillna("").apply(to_canon).replace("", None)
    a2_t2 = df_t["area2"].fillna("").apply(to_canon).replace("", None) \
        if "area2" in df_t.columns else pd.Series([None]*len(df_t))
    df_t["area_canon"]  = usu_t2.combine_first(a2_t2).combine_first(sol_t2).fillna("—")
    df_t["area_usuario"] = df_t["area_canon"]

    if area_t != "All":
        df_t = df_t[df_t["area_canon"] == area_t]
    if wf_t != "All":
        df_t = df_t[df_t["workflow"] == wf_t]
    if st_t != "All":
        df_t = df_t[df_t["status"] == st_t]
    if d1_t == "— No data —":
        df_t = df_t[df_t["d1_status"].isna() | (df_t["d1_status"] == "")]
    elif d1_t != "All":
        df_t = df_t[df_t["d1_status"].fillna("") == d1_t]
    if search_t.strip():
        s = search_t.strip().lower()
        mask = pd.Series(False, index=df_t.index)
        for col in ["number", "area_usuario", "workflow", "reference", "works_performed_by", "created_by"]:
            if col in df_t.columns:
                mask |= df_t[col].fillna("").str.lower().str.contains(s, regex=False)
        df_t = df_t[mask]

    # ── D1 metrics (reactive to filters) ─────────────────────────────────────
    total_f  = len(df_t)
    d1_yes_f = int((df_t["d1_status"] == "YES").sum())          if total_f else 0
    d1_ong_f = int((df_t["d1_status"] == "On-going").sum())     if total_f else 0
    d1_doc_f = int((df_t["d1_status"] == "Documentation").sum()) if total_f else 0
    d1_fi_f  = int((df_t["d1_status"] == "F-Issue / NCR").sum()) if total_f else 0
    d1_non_f = int((df_t["d1_status"].isna() | (df_t["d1_status"] == "")).sum()) if total_f else 0

    dm1, dm2, dm3, dm4, dm5, dm6 = st.columns(6)
    dm1.metric("Total QICs",          f"{total_f:,}")
    dm2.metric("D1 = YES ✅",         f"{d1_yes_f:,}",
               f"{d1_yes_f/total_f*100:.1f}%" if total_f else "")
    dm3.metric("D1 On-going 🟡",      f"{d1_ong_f:,}")
    dm4.metric("D1 Documentation 🔵", f"{d1_doc_f:,}")
    dm5.metric("D1 F-Issue/NCR 🔴",    f"{d1_fi_f:,}")
    dm6.metric("No D1 data ⬜",        f"{d1_non_f:,}")

    st.divider()

    # ── Table ─────────────────────────────────────────────────────────────────
    df_display = df_t.drop(columns=["detail_url", "area_canon", "sotralink_area"], errors="ignore").copy()
    df_display["attachments"] = df_display["attachments"].apply(
        lambda x: f"📎 {count_attachments(x)}" if count_attachments(x) > 0 else ""
    )
    for col in df_display.columns:
        if df_display[col].dtype == object:
            df_display[col] = df_display[col].fillna("")

    def style_row(row):
        styles = [""] * len(row)
        if "d1_status" in row.index:
            d1_idx = list(row.index).index("d1_status")
            val = row["d1_status"]
            bg  = D1_CELL_BG.get(val, "#f5f5f5" if val == "" else "")
            fg  = D1_CELL_FG.get(val, "#757575" if val == "" else "")
            if bg:
                styles[d1_idx] = f"background-color: {bg}; color: {fg}; font-weight: 600"
            elif val == "":
                styles[d1_idx] = "background-color: #f5f5f5; color: #BDBDBD"
        for i, col in enumerate(row.index):
            if str(row[col]).strip() == "" and col != "d1_status":
                styles[i] = "background-color: #fafafa; color: #BDBDBD"
        return styles

    st.caption(
        f"**{len(df_display):,}** records — grey cells = data pending scraping  |  "
        f"D1=YES: **{d1_yes_f:,}** / {total_f:,}"
    )

    styled = df_display.style.apply(style_row, axis=1)
    st.dataframe(
        styled,
        use_container_width=True,
        hide_index=True,
        height=560,
        column_config={
            "number":             st.column_config.TextColumn("No.",               width=140),
            "area_usuario":       st.column_config.TextColumn("Area",              width=130),
            "workflow":           st.column_config.TextColumn("Workflow",           width=210),
            "status":             st.column_config.TextColumn("Status",             width=120),
            "d1_status":          st.column_config.TextColumn("D1",                width=110),
            "reference":          st.column_config.TextColumn("Reference",          width=220),
            "works_performed_by": st.column_config.TextColumn("Works performed by", width=180),
            "linked_tasks_count": st.column_config.NumberColumn("Tasks",            width=60),
            "created_by":         st.column_config.TextColumn("Created by",         width=160),
            "created_date":       st.column_config.TextColumn("Created date",       width=130),
            "attachments":        st.column_config.TextColumn("Attachments",        width=80),
            "d1_comment":         st.column_config.TextColumn("D1 Comment",         width=200),
        },
    )

    # ── Link to Dalux ─────────────────────────────────────────────────────────
    if not df_t.empty and "detail_url" in df_t.columns:
        with st.expander("🔗 Open record in Dalux"):
            sel = st.selectbox("QIC number", df_t["number"].tolist(), key="t_sel_link")
            row_url = df_t[df_t["number"] == sel]["detail_url"].iloc[0]
            if row_url and str(row_url).startswith("http"):
                st.markdown(f"[Open {sel} in Dalux →]({row_url})")
            else:
                st.caption("URL not available — scrape the detail for this record first.")

    # ── Reference field normalization panel ───────────────────────────────────
    with st.expander("ℹ️ Reference field — how it is populated per workflow"):
        st.markdown("""
The `reference` field is extracted from different Excel/form columns depending on the workflow version.
The table below shows which source column was found for each workflow in the exported data.
""")
        ref_data = q("""
            SELECT workflow, values_json FROM checklists
            WHERE type='QIC' AND values_json IS NOT NULL AND values_json != '{}'
            LIMIT 2000
        """)
        REF_COLS = [
            "Drawing", "Road number/Structure number", "Structure number/Road number",
            "Road number", "Structure number",
        ]
        wf_ref_map: dict[str, set] = {}
        for _, row in ref_data.iterrows():
            try:
                vj = json.loads(row["values_json"] or "{}")
            except Exception:
                continue
            wf = row["workflow"] or "—"
            for col in REF_COLS:
                if col in vj and vj[col]:
                    wf_ref_map.setdefault(wf, set()).add(col)

        rows_ref = [
            {"Workflow": wf, "Reference field(s) in form": ", ".join(sorted(cols))}
            for wf, cols in sorted(wf_ref_map.items())
        ]
        if rows_ref:
            st.dataframe(pd.DataFrame(rows_ref), hide_index=True, use_container_width=True)
        else:
            st.caption("No reference field data found in values_json yet.")
