"""Data shaping for the dashboard, kept out of the UI file so it can be unit-tested."""
from __future__ import annotations

import json

import pandas as pd

from . import db

BUCKET_ORDER = ["0-30", "31-60", "61-90", "91-120", "121-180", "180+"]
STATUS_LABELS = {
    "no_response": "No response", "acknowledged": "Acknowledged", "pending": "Pending",
    "denied": "Denied", "partially_paid": "Partially paid", "appealed": "Appealed",
}


def _breakdown(v) -> dict:
    if v is None:
        return {"factors": []}
    return v if isinstance(v, dict) else json.loads(v)


def why_text(breakdown) -> str:
    """Two biggest positive contributors, as a short sentence for the worklist."""
    factors = [f for f in _breakdown(breakdown)["factors"] if f["points"] > 0]
    factors.sort(key=lambda f: f["points"], reverse=True)
    return " · ".join(f["reason"] for f in factors[:2])


def factor_table(breakdown) -> pd.DataFrame:
    rows = [{"Factor": f["label"], "Input": f["raw"], "Normalized (0-1)": f["normalized"],
             "Weight": f["weight"], "Points": f["points"], "Why": f["reason"]}
            for f in _breakdown(breakdown)["factors"]]
    return pd.DataFrame(rows)


def worklist(conn) -> pd.DataFrame:
    df = db.query_named(conn, "worklist")
    df["why"] = df["breakdown"].map(why_text)
    df["status_label"] = df["status"].map(STATUS_LABELS).fillna(df["status"])
    df["days_to_deadline"] = df["days_to_deadline"].astype("Int64")
    df["rank"] = range(1, len(df) + 1)
    return df


def filter_worklist(df: pd.DataFrame, payers=None, statuses=None, buckets=None,
                    min_score: float = 0.0) -> pd.DataFrame:
    out = df
    if payers:
        out = out[out["payer_name"].isin(payers)]
    if statuses:
        out = out[out["status_label"].isin(statuses)]
    if buckets:
        out = out[out["aging_bucket"].isin(buckets)]
    return out[out["score"].fillna(0) >= min_score]


def overview(conn, lookback_days: int = 365) -> dict[str, pd.DataFrame]:
    p = {"lookback_days": int(lookback_days)}
    return {
        "kpis": db.query_named(conn, "kpis"),
        "days_in_ar": db.query_named(conn, "days_in_ar"),
        "days_in_ar_by_payer": db.query_named(conn, "days_in_ar_by_payer"),
        "aging": db.query_named(conn, "aging_buckets"),
        "aging_by_payer": db.query_named(conn, "aging_by_payer"),
        "denial_rate": db.query_named(conn, "denial_rate_by_payer", p),
        "top_reasons": db.query_named(conn, "top_denial_reasons", {**p, "limit": 10}),
    }


def snapshot(conn) -> dict:
    df = db.query_df(conn, "SELECT as_of_date, seed, note FROM ar.ar_snapshot")
    return df.iloc[0].to_dict() if not df.empty else {}
