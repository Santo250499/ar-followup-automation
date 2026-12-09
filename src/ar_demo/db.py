"""Thin Postgres helpers (psycopg 3). Keeps SQL in .sql files, not in Python strings."""
from __future__ import annotations

import math
import os
from decimal import Decimal
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = REPO_ROOT / "sql"
SCHEMA_FILE = REPO_ROOT / "db" / "schema.sql"

DEFAULT_DSN = "postgresql://ar_demo:ar_demo@localhost:5432/ar_demo"


def dsn_from_env() -> str:
    return os.environ.get("AR_DEMO_DSN", DEFAULT_DSN)


def connect(dsn: str | None = None):
    import psycopg  # imported lazily so pure-Python modules work without a driver

    return psycopg.connect(dsn or dsn_from_env(), autocommit=True)


def read_sql(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text()


def execute(conn, sql: str, params=None) -> None:
    with conn.cursor() as cur:
        cur.execute(sql, params)


def executemany(conn, sql: str, rows) -> None:
    with conn.cursor() as cur:
        cur.executemany(sql, rows)


def run_script(conn, sql_text: str) -> None:
    """Run a multi-statement script (no parameters)."""
    with conn.cursor() as cur:
        cur.execute(sql_text)


def _clean(v):
    if isinstance(v, Decimal):
        return float(v)
    return v


def query_df(conn, sql: str, params=None) -> pd.DataFrame:
    """Run a query and return a DataFrame with Decimals converted to floats."""
    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        rows = [[_clean(v) for v in r] for r in cur.fetchall()]
    return pd.DataFrame(rows, columns=cols)


def query_named(conn, name: str, params=None) -> pd.DataFrame:
    return query_df(conn, read_sql(name), params)


def records(df: pd.DataFrame) -> list[dict]:
    """DataFrame -> list of dicts with NaN/NaT turned into None (scoring-friendly)."""
    out = []
    for rec in df.to_dict(orient="records"):
        clean = {}
        for k, v in rec.items():
            if v is pd.NaT or (isinstance(v, float) and math.isnan(v)):
                v = None
            clean[k] = v
        out.append(clean)
    return out
