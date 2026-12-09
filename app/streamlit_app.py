"""AR Follow-up dashboard (Streamlit).

    streamlit run app/streamlit_app.py

PERSONAL DEMO — SYNTHETIC DATA ONLY. No real patients, payers or PHI.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from ar_demo import DEMO_LABEL, db, llm, pipeline  # noqa: E402
from ar_demo import dashboard_data as dd  # noqa: E402
from ar_demo.scoring import WEIGHTS, score_claim  # noqa: E402

st.set_page_config(page_title="AR Follow-up · Demo", page_icon="📋", layout="wide")


# --------------------------------------------------------------------------
# Connections and cached data
# --------------------------------------------------------------------------
@st.cache_resource
def get_conn():
    return db.connect()


@st.cache_data(ttl=120, show_spinner=False)
def load_overview(lookback_days: int):
    return dd.overview(get_conn(), lookback_days)


@st.cache_data(ttl=120, show_spinner=False)
def load_worklist():
    return dd.worklist(get_conn())


@st.cache_data(ttl=120, show_spinner=False)
def load_rows():
    return {r["claim_id"]: r for r in pipeline.open_claim_rows(get_conn())}


def refresh():
    load_overview.clear()
    load_worklist.clear()
    load_rows.clear()


def money(x) -> str:
    return f"${float(x or 0):,.0f}"


# --------------------------------------------------------------------------
# Header + sidebar
# --------------------------------------------------------------------------
st.title("AR Follow-up Worklist")
st.warning(f"**{DEMO_LABEL}**. Built as a personal portfolio project. Scores and "
           "suggestions are illustrative and not billing, coding or legal advice.", icon="🧪")

try:
    conn = get_conn()
    snap = dd.snapshot(conn)
except Exception as exc:  # pragma: no cover - shown to the user
    st.error(f"Can't reach Postgres ({type(exc).__name__}). Start it with `docker compose up -d` "
             "and load data with `python -m ar_demo.cli init-db`.")
    st.stop()

if not snap:
    st.info("Database is empty. Load synthetic data with `python -m ar_demo.cli init-db`.")
    st.stop()

complete = llm.anthropic_complete_fn()

with st.sidebar:
    st.subheader("Demo settings")
    st.caption(f"Data as of **{snap['as_of_date']}** · seed {snap['seed']}")
    lookback = st.slider("Denial lookback (days)", 30, 365, 365, step=15)
    if complete:
        st.success(f"LLM: {getattr(complete, 'model', 'configured')}", icon="✨")
    else:
        st.info("LLM off: set ANTHROPIC_API_KEY. Rules-based suggestions are used.", icon="📐")
    with st.expander("Regenerate synthetic data"):
        new_as_of = st.date_input("As-of date", value=date.today())
        new_seed = st.number_input("Seed", value=42, step=1)
        if st.button("Rebuild database", type="secondary"):
            with st.spinner("Generating 500 open + 1,500 closed synthetic claims…"):
                pipeline.init_db(conn, seed=int(new_seed), as_of=new_as_of)
            refresh()
            st.rerun()
    with st.expander("How the score works"):
        st.markdown(
            "\n".join(f"- **{k}**: up to {v:.0f} pts" for k, v in WEIGHTS.items())
            + "\n- **recently worked** (< 7 days): −10 pts\n\n"
            "Each claim shows exactly which factors contributed. See `src/ar_demo/scoring.py`."
        )

ov = load_overview(lookback)
wl = load_worklist()
rows = load_rows()

tab_over, tab_den, tab_work, tab_claim = st.tabs(
    ["Overview", "Denials", "Priority worklist", "Claim detail"])

# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------
with tab_over:
    k, dar = ov["kpis"].iloc[0], ov["days_in_ar"].iloc[0]
    c = st.columns(5)
    c[0].metric("Open AR", money(k["open_ar"]), help="Expected (contracted) amount minus paid")
    c[1].metric("Open claims", f"{int(k['open_claims']):,}")
    c[2].metric("Days in AR", f"{dar['days_in_ar']:.1f}",
                help="Open AR ÷ average daily net charges, trailing 90 days")
    c[3].metric("AR > 90 days", f"{k['pct_ar_over_90']:.1f}%")
    c[4].metric("Deadlines ≤ 14 days", int(k["deadlines_next_14d"]),
                delta=f"{int(k['deadlines_missed'])} already missed", delta_color="inverse")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Aging buckets (by date of service)")
        aging = ov["aging"]
        chart = alt.Chart(aging).mark_bar().encode(
            x=alt.X("bucket:N", sort=dd.BUCKET_ORDER, title="Days since date of service"),
            y=alt.Y("balance:Q", title="Open balance ($)"),
            tooltip=["bucket", "claims", alt.Tooltip("balance:Q", format="$,.0f"), "pct_of_ar"],
        ).properties(height=300)
        st.altair_chart(chart, width="stretch")
    with right:
        st.subheader("Days in AR by payer")
        st.dataframe(ov["days_in_ar_by_payer"].drop(columns=["payer_id"]), hide_index=True,
                     width="stretch",
                     column_config={"open_ar": st.column_config.NumberColumn("Open AR", format="$%.0f")})

    st.subheader("Open balance by payer × aging bucket")
    st.dataframe(ov["aging_by_payer"].drop(columns=["payer_id"]).fillna(0), hide_index=True,
                 width="stretch",
                 column_config={b: st.column_config.NumberColumn(b, format="$%.0f")
                                for b in dd.BUCKET_ORDER + ["total"]})

# --------------------------------------------------------------------------
# Denials
# --------------------------------------------------------------------------
with tab_den:
    dr = ov["denial_rate"]
    overall = dr[dr["payer_id"] == "ALL"].iloc[0]
    by_payer = dr[dr["payer_id"] != "ALL"]
    c = st.columns(3)
    c[0].metric(f"First-pass denial rate ({lookback}d)", f"{overall['denial_rate_pct']:.1f}%")
    c[1].metric("Claims denied", f"{int(overall['denied_claims']):,}")
    c[2].metric("Expected $ denied", money(overall["denied_expected_amount"]))

    left, right = st.columns(2)
    with left:
        st.subheader("Denial rate by payer")
        chart = alt.Chart(by_payer).mark_bar().encode(
            y=alt.Y("payer_name:N", sort="-x", title=None),
            x=alt.X("denial_rate_pct:Q", title="First-pass denial rate (%)"),
            tooltip=["payer_name", "adjudicated_claims", "denied_claims", "denial_rate_pct"],
        ).properties(height=300)
        rule = alt.Chart(pd.DataFrame({"x": [overall["denial_rate_pct"]]})).mark_rule(
            strokeDash=[4, 4]).encode(x="x:Q")
        st.altair_chart(chart + rule, width="stretch")
        st.caption("Dashed line = all-payer rate.")
    with right:
        st.subheader("Top denial reasons")
        tr = ov["top_reasons"]
        chart = alt.Chart(tr).mark_bar().encode(
            y=alt.Y("denial_code:N", sort="-x", title=None),
            x=alt.X("denials:Q", title="Denials"),
            color=alt.Color("category:N", title="Category"),
            tooltip=["denial_code", "description", "category", "denials", "pct_of_denials"],
        ).properties(height=300)
        st.altair_chart(chart, width="stretch")

    st.dataframe(
        ov["top_reasons"][["denial_code", "description", "category", "is_correctable", "denials",
                           "pct_of_denials", "denied_amount", "still_open_claims",
                           "still_open_balance", "typical_action"]],
        hide_index=True, width="stretch",
        column_config={
            "denied_amount": st.column_config.NumberColumn("Denied $", format="$%.0f"),
            "still_open_balance": st.column_config.NumberColumn("Still open $", format="$%.0f"),
            "is_correctable": st.column_config.CheckboxColumn("Correctable"),
        })

# --------------------------------------------------------------------------
# Worklist
# --------------------------------------------------------------------------
with tab_work:
    f = st.columns([2, 2, 2, 1])
    payers = f[0].multiselect("Payer", sorted(wl["payer_name"].unique()))
    statuses = f[1].multiselect("Status", sorted(wl["status_label"].unique()))
    buckets = f[2].multiselect("Aging bucket", dd.BUCKET_ORDER)
    min_score = f[3].number_input("Min score", 0, 100, 0, step=5)
    view = dd.filter_worklist(wl, payers, statuses, buckets, min_score)

    st.caption(f"{len(view):,} of {len(wl):,} open claims · {money(view['balance'].sum())} "
               "· sorted by priority score")
    st.dataframe(
        view[["rank", "score", "claim_number", "payer_name", "status_label", "denial_code",
              "age_days", "balance", "days_to_deadline", "why"]].head(200),
        hide_index=True, width="stretch", height=420,
        column_config={
            "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100,
                                                     format="%.1f"),
            "balance": st.column_config.NumberColumn("Balance", format="$%.2f"),
            "days_to_deadline": st.column_config.NumberColumn("Days to deadline"),
            "why": st.column_config.TextColumn("Why it ranks here", width="large"),
            "status_label": "Status",
        })

    st.subheader("Draft next steps for the top items")
    n_top = st.slider("How many", 1, 10, 5)
    if st.button(f"Draft next action + call script for top {n_top}", type="primary"):
        for cid in view["claim_id"].head(n_top):
            row = rows[int(cid)]
            s = pipeline.suggestion_for(conn, row, score_claim(row), complete)
            with st.expander(f"{row['claim_number']} · {row['payer_name']} · "
                             f"{llm.ALLOWED_ACTIONS[s['next_action']]}"):
                st.caption(f"Source: {s['source']}" + (f" ({s['model']})" if s.get("model") else ""))
                st.write(s["rationale"])
                st.markdown("\n".join(f"{i}. {ln}" for i, ln in
                                      enumerate(llm.render_script(s["call_script"], row), 1)))
                for w in s.get("warnings", []):
                    st.caption(f"⚠️ {w}")

# --------------------------------------------------------------------------
# Claim detail
# --------------------------------------------------------------------------
with tab_claim:
    options = wl["claim_id"].tolist()
    labels = {int(r.claim_id): f"#{r.rank} · {r.claim_number} · {r.payer_name} · score {r.score}"
              for r in wl.itertuples()}
    cid = st.selectbox("Claim (ranked)", options, format_func=lambda x: labels[int(x)])
    row = rows[int(cid)]
    result = score_claim(row)

    c = st.columns(5)
    c[0].metric("Priority score", f"{result.score:.1f}")
    c[1].metric("Balance", money(row["balance"]))
    c[2].metric("Age", f"{int(row['age_days'])} days")
    c[3].metric("Status", dd.STATUS_LABELS.get(row["status"], row["status"]))
    dtd = row.get("days_to_deadline")
    c[4].metric("Deadline", "none" if dtd is None else f"{int(dtd)} days",
                help=f"Type: {row['deadline_type'].replace('_', ' ')}")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Why this score")
        ft = dd.factor_table(result.to_json())
        chart = alt.Chart(ft).mark_bar().encode(
            y=alt.Y("Factor:N", sort=None, title=None),
            x=alt.X("Points:Q", scale=alt.Scale(domain=[-10, 30])),
            color=alt.condition(alt.datum.Points < 0, alt.value("#b45309"), alt.value("#2563eb")),
            tooltip=["Factor", "Input", "Points", "Why"],
        ).properties(height=200)
        st.altair_chart(chart, width="stretch")
        st.dataframe(ft, hide_index=True, width="stretch")
    with right:
        st.subheader("Claim facts (synthetic)")
        facts = {k: row.get(k) for k in ["claim_number", "payer_name", "payer_phone", "member_id",
                                         "cpt_code", "date_of_service", "submitted_date",
                                         "denial_code", "denial_description", "billed_amount",
                                         "expected_amount", "paid_amount", "followup_count",
                                         "last_followup_date"]}
        st.dataframe(pd.DataFrame({"field": facts.keys(), "value": [str(v) for v in facts.values()]}),
                     hide_index=True, width="stretch")

    st.subheader("Timeline")
    st.dataframe(db.query_named(conn, "claim_timeline", {"claim_id": int(cid)}),
                 hide_index=True, width="stretch")

    st.subheader("Suggested next action")
    if st.button("Draft next action + payer call script", key="suggest_one", type="primary"):
        st.session_state[f"sugg_{cid}"] = pipeline.suggestion_for(conn, row, result, complete)
    s = st.session_state.get(f"sugg_{cid}")
    if s:
        st.markdown(f"**{llm.ALLOWED_ACTIONS[s['next_action']]}** (`{s['next_action']}`) · "
                    f"source: {s['source']}")
        st.write(s["rationale"])
        st.markdown("**Call script** (draft for a human to review)")
        st.markdown("\n".join(f"{i}. {ln}" for i, ln in
                              enumerate(llm.render_script(s["call_script"], row), 1)))
        if s.get("have_ready"):
            st.markdown("**Have ready:** " + "; ".join(s["have_ready"]))
        if s.get("escalate_if"):
            st.markdown(f"**Escalate if:** {s['escalate_if']}")
        for w in s.get("warnings", []):
            st.caption(f"⚠️ {w}")

    with st.form("log_followup", clear_on_submit=True):
        note = st.text_input("Log a follow-up call (demo write-back)",
                             placeholder="e.g. Rep Sam, ref #A123: corrected claim requested")
        if st.form_submit_button("Save follow-up") and note.strip():
            pipeline.log_followup(conn, int(cid), note.strip())
            refresh()
            st.success("Saved. The claim is snoozed for 7 days and the worklist was re-scored.")
            st.rerun()
