"""Command line entry point.

    python -m ar_demo.cli init-db [--as-of 2026-10-26] [--seed 42]
    python -m ar_demo.cli rescore
    python -m ar_demo.cli top --n 10
    python -m ar_demo.cli suggest --n 5          # LLM if ANTHROPIC_API_KEY is set, else rules
"""
from __future__ import annotations

import argparse
from datetime import date

from . import DEMO_LABEL, db, llm, pipeline
from .scoring import score_claim


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=f"AR follow-up demo. {DEMO_LABEL}")
    ap.add_argument("--dsn", default=None, help="Postgres DSN (default: $AR_DEMO_DSN)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init-db", help="(Re)create schema, load synthetic data, score")
    p.add_argument("--open", type=int, default=500)
    p.add_argument("--closed", type=int, default=1500)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--as-of", type=date.fromisoformat, default=None)

    sub.add_parser("rescore", help="Recompute priority scores")
    p = sub.add_parser("top", help="Print the top-N worklist")
    p.add_argument("--n", type=int, default=10)
    p = sub.add_parser("suggest", help="Next action + call script for the top-N claims")
    p.add_argument("--n", type=int, default=3)

    args = ap.parse_args(argv)
    with db.connect(args.dsn) as conn:
        if args.cmd == "init-db":
            data = pipeline.init_db(conn, args.open, args.closed, args.seed, args.as_of)
            print(f"Loaded {len(data.claims)} synthetic claims "
                  f"({len(data.open_claims)} open) as of {data.as_of}. {DEMO_LABEL}")
        elif args.cmd == "rescore":
            print(f"Scored {len(pipeline.rescore(conn))} open claims")
        elif args.cmd == "top":
            df = db.query_named(conn, "worklist").head(args.n)
            df["days_to_deadline"] = df["days_to_deadline"].astype("Int64")
            print(df[["score", "claim_number", "payer_name", "status", "denial_code",
                      "age_days", "balance", "days_to_deadline"]].to_string(index=False))
        elif args.cmd == "suggest":
            complete = llm.anthropic_complete_fn()
            rows = {r["claim_id"]: r for r in pipeline.open_claim_rows(conn)}
            top = db.query_named(conn, "worklist").head(args.n)
            for cid in top["claim_id"]:
                row = rows[int(cid)]
                s = pipeline.suggestion_for(conn, row, score_claim(row), complete)
                print(f"\n=== {row['claim_number']}  score {score_claim(row).score}  "
                      f"[{s['source']}] -> {s['next_action']}")
                print("Why:", s["rationale"])
                for line in llm.render_script(s["call_script"], row):
                    print("  -", line)
                for w in s.get("warnings", []):
                    print("  ! ", w)


if __name__ == "__main__":
    main()
