"""Database pipeline: create schema, load synthetic data, score, cache suggestions."""
from __future__ import annotations

import json
from datetime import date

from . import db
from .generator import GeneratedData, generate
from .scoring import ScoreResult, score_claims

CLAIM_COLS = ["claim_id", "claim_number", "patient_id", "provider_id", "payer_id", "cpt_code",
              "date_of_service", "submitted_date", "billed_amount", "expected_amount",
              "paid_amount", "status", "denial_code", "adjudicated_date",
              "last_followup_date", "followup_count", "is_open"]
EVENT_COLS = ["claim_id", "event_date", "event_type", "amount", "denial_code", "note"]


def _insert(conn, table: str, cols: list[str], rows: list[dict]) -> None:
    placeholders = ", ".join(["%s"] * len(cols))
    sql = f"INSERT INTO ar.{table} ({', '.join(cols)}) VALUES ({placeholders})"
    db.executemany(conn, sql, [tuple(r[c] for c in cols) for r in rows])


def create_schema(conn) -> None:
    db.run_script(conn, db.SCHEMA_FILE.read_text())


def load_data(conn, data: GeneratedData) -> None:
    db.execute(conn, "INSERT INTO ar.ar_snapshot (as_of_date, seed) VALUES (%s, %s)",
               (data.as_of, data.seed))
    _insert(conn, "payers", list(data.payers[0].keys()), data.payers)
    _insert(conn, "providers", list(data.providers[0].keys()), data.providers)
    _insert(conn, "patients", list(data.patients[0].keys()), data.patients)
    _insert(conn, "denial_reasons", list(data.denial_reasons[0].keys()), data.denial_reasons)
    _insert(conn, "claims", CLAIM_COLS, data.claims)
    _insert(conn, "claim_events", EVENT_COLS, data.events)


def open_claim_rows(conn) -> list[dict]:
    return db.records(db.query_df(conn, "SELECT * FROM ar.v_open_claims ORDER BY claim_id"))


def save_scores(conn, results: list[ScoreResult]) -> None:
    db.execute(conn, "DELETE FROM ar.claim_scores")
    db.executemany(
        conn,
        "INSERT INTO ar.claim_scores (claim_id, score, score_version, breakdown) "
        "VALUES (%s, %s, %s, %s::jsonb)",
        [(r.claim_id, r.score, r.version, json.dumps(r.to_json())) for r in results],
    )


def rescore(conn) -> list[ScoreResult]:
    results = score_claims(open_claim_rows(conn))
    save_scores(conn, results)
    return results


def init_db(conn, n_open=500, n_closed=1500, seed=42, as_of: date | None = None) -> GeneratedData:
    data = generate(n_open=n_open, n_closed=n_closed, seed=seed, as_of=as_of)
    create_schema(conn)
    load_data(conn, data)
    rescore(conn)
    return data


def log_followup(conn, claim_id: int, note: str) -> None:
    """Record a follow-up call (demo write path) and re-score so the claim is snoozed."""
    as_of = db.query_df(conn, "SELECT as_of_date FROM ar.ar_snapshot")["as_of_date"].iloc[0]
    db.execute(conn, "INSERT INTO ar.claim_events (claim_id, event_date, event_type, note) "
                     "VALUES (%s, %s, 'followup_call', %s)", (claim_id, as_of, note[:500]))
    db.execute(conn, "UPDATE ar.claims SET last_followup_date = %s, "
                     "followup_count = followup_count + 1 WHERE claim_id = %s", (as_of, claim_id))
    rescore(conn)


# ---- LLM suggestion cache ------------------------------------------------
def get_cached_suggestion(conn, claim_id: int, cache_key: str) -> dict | None:
    df = db.query_df(conn, "SELECT payload FROM ar.llm_suggestions "
                           "WHERE claim_id = %s AND cache_key = %s", (claim_id, cache_key))
    if df.empty:
        return None
    payload = df["payload"].iloc[0]
    return payload if isinstance(payload, dict) else json.loads(payload)


def suggestion_for(conn, row: dict, score: ScoreResult, complete=None) -> dict:
    """LLM suggestion with a DB cache; rules fallback is never cached (it's free)."""
    from . import llm

    if complete is None:
        return llm.suggest(row, score, None).to_dict()
    model = getattr(complete, "model", None) or "unknown"
    system, user = llm.build_prompt(row, score)
    key = llm.cache_key(system, user, model)
    cached = get_cached_suggestion(conn, int(row["claim_id"]), key)
    if cached:
        return {**cached, "warnings": cached.get("warnings", []) + ["Served from cache"]}
    s = llm.suggest(row, score, complete, model)
    if s.source == "llm":
        save_suggestion(conn, int(row["claim_id"]), key, s.to_dict())
    return s.to_dict()


def save_suggestion(conn, claim_id: int, cache_key: str, suggestion: dict) -> None:
    db.execute(
        conn,
        "INSERT INTO ar.llm_suggestions (claim_id, cache_key, source, model, next_action, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s::jsonb) ON CONFLICT (claim_id, cache_key) DO NOTHING",
        (claim_id, cache_key, suggestion["source"], suggestion.get("model"),
         suggestion["next_action"], json.dumps(suggestion)),
    )
