# AR Follow-up Automation (medical billing)

> **Personal demo project. Synthetic data only.** No real patients, payers, claims or PHI.
> Payer names are fictional, phone numbers use the reserved 555-01xx range, URLs use the
> reserved `.example` domain, and patients are pseudonymous IDs with a birth year only.
> Scores and suggestions are illustrative, not billing, coding or legal advice.

**Live demo:** https://nts-ar-followup-demo.vercel.app — runs in your browser, nothing to install
**Walkthrough video (84 s, captions, no sound):** [watch on the portfolio](https://tanvirmannan.vercel.app/projects/ar-followup-automation#screenshots) · [download MP4](media/walkthrough.mp4)
**Also on:** [NTS AI Lab](https://ntsailab.com/demos/ar-followup-automation) · [Portfolio case study](https://tanvirmannan.vercel.app/projects/ar-followup-automation)

[![AR Follow-up Automation walkthrough](media/walkthrough-poster.jpg)](https://tanvirmannan.vercel.app/projects/ar-followup-automation#screenshots)

This repository holds the full Python + PostgreSQL + Streamlit project and, in `web-demo/`, the
browser-only replica used for the live demo. The web demo uses the same scoring rules as
`src/ar_demo/scoring.py` and the same 11 next actions as `src/ar_demo/llm.py`.

## The problem

A billing team's open accounts receivable (AR) is hundreds of unpaid claims, and there are
never enough hours to call every payer. Teams usually work the list oldest-first or
biggest-first, which misses the claims that are about to become unrecoverable: a denial
whose appeal window closes next week, or a claim the payer never received that is near its
timely-filing limit. Once those deadlines pass, the money is usually gone.

This tool answers three questions every morning:

1. **How healthy is AR?** Days in AR, aging buckets, denial rate by payer, top denial reasons.
2. **Which claims should we work first, and why?** A priority score whose every point is explained.
3. **What exactly do we do on each one?** A suggested next action and a draft payer-call script.

## What it does

| Piece | Where |
|---|---|
| Synthetic data generator: 500 open claims + 1,500 closed claims of history, 7 payers, CARC denial codes, full event timelines; deterministic by seed | `src/ar_demo/generator.py` |
| Postgres schema, including `v_open_claims` (balance, age, governing deadline, aging bucket) | `db/schema.sql` |
| SQL: KPIs, days in AR (total and by payer), aging buckets, payer × bucket pivot, first-pass denial rate by payer, top denial reasons, worklist, claim timeline | `sql/*.sql` |
| Explainable priority score (age, amount, deadline, denial type, recent-touch snooze) | `src/ar_demo/scoring.py` |
| LLM next action + payer-call script, with guardrails and a rules fallback | `src/ar_demo/llm.py` |
| Streamlit dashboard: Overview · Denials · Priority worklist · Claim detail | `app/streamlit_app.py` |
| CLI: `init-db`, `rescore`, `top`, `suggest` | `src/ar_demo/cli.py` |
| Tests: unit, Postgres integration, Streamlit smoke | `tests/` |

## Tech

Python 3.10+ · PostgreSQL 16 · psycopg 3 · pandas · Streamlit + Altair · Anthropic API (optional) · pytest · Docker Compose.

```
generator.py ──► Postgres (schema ar) ──► sql/*.sql ──► Streamlit dashboard
                       ▲   │                               │
          claim_scores │   └─► v_open_claims ─► scoring.py ┤
                       └────────────────────── (stored)    └─► llm.py ─► llm_suggestions (cache + audit)
```

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
cp .env.example .env              # optionally add ANTHROPIC_API_KEY
make up                           # Postgres 16 in Docker (also creates ar_demo_test)
make install
make init                         # schema + 2,000 synthetic claims + scores
make app                          # http://localhost:8501
make test
```

Without Make: `docker compose up -d`, `pip install -r requirements.txt && pip install -e .`,
`python -m ar_demo.cli init-db`, `streamlit run app/streamlit_app.py`, `pytest`.

The CLI works on its own too:

```bash
python -m ar_demo.cli top --n 10
python -m ar_demo.cli suggest --n 3     # uses the LLM if ANTHROPIC_API_KEY is set
python -m ar_demo.generator --out data/synthetic   # CSVs, no database needed
```

## Metric definitions

All ages and deadlines are computed against one **as-of date** stored in `ar.ar_snapshot`.
That keeps the demo reproducible; a production system would use `current_date`.

- **Balance** = expected (contracted) amount − paid. AR is measured net, not at gross charges.
- **Age / aging bucket**: days from date of service: 0-30, 31-60, 61-90, 91-120, 121-180, 180+.
  Every bucket is always returned, even when empty.
- **Days in AR** = open AR ÷ (net charges with date of service in the trailing 90 days ÷ 90).
  Both sides are net so the ratio is consistent; mixing gross charges with net AR flatters it.
- **First-pass denial rate** = claims whose *first* payer decision was a denial ÷ claims with a
  first decision in the lookback window. It comes from the event history, so a claim later paid
  on appeal still counts as a first-pass denial.
- **Governing deadline**: denied or partially paid → appeal window from the payer decision;
  no response → timely-filing limit from date of service; otherwise none.

## Priority score (0-100)

A plain weighted sum, so anyone on the team can check the arithmetic.

| Factor | Max points | How it's normalized |
|---|---|---|
| Age | 25 | days since service ÷ 180, capped at 1 |
| Balance | 25 | log scale from $50 (0) to $25,000 (1), so tiny balances don't top the list |
| Deadline urgency | 30 | ≤ 14 days left = 1; ≥ 90 days = 0; linear between. Missed deadline = 0.5 (still needs a decision) |
| Denial / status | 20 | denial category value (eligibility & coding high, duplicate & non-covered low); underpaid, silent and slow claims get their own values |
| Recently worked | −10 | if a follow-up was logged in the last 7 days (snooze) |

Each claim stores its full breakdown (`ar.claim_scores.breakdown`, JSON) with a one-line reason
per factor. The worklist shows the top two reasons; the claim page shows all of them.
The formula lives only in Python; SQL consumers read the stored scores.

## LLM next action and call script

- The model gets the **minimum necessary** fields: no patient ID, member ID or birth year.
  Identifiers like the member ID are filled into the script **locally**, after the call.
- It must pick `next_action` from a fixed list of 11 actions and reply in JSON.
- Output is validated: action in the list, script shape, and a **hallucination guard** that
  rejects any dollar amount not present in the claim data.
- No API key, an API error, unparseable output or a failed check → deterministic
  **rules-based fallback**. The UI always shows which source produced the suggestion and why.
- Valid LLM results are cached in `ar.llm_suggestions` (an audit trail and cost control).
- Suggestions are drafts. Nothing is sent to a payer. A human logs the call, which snoozes the claim.

## Tests

```bash
pytest -q                                                 # unit tests always run
AR_DEMO_TEST_DSN=postgresql://ar_demo:ar_demo@localhost:5432/ar_demo_test pytest -q
```

- **Unit**: generator invariants and determinism, every scoring factor's boundaries and
  monotonicity, LLM validation (bad action, invented amounts, garbage output, API errors,
  prompt minimization), dashboard data shaping.
- **Integration** (real Postgres): every SQL query is cross-checked against an independent
  Python calculation over the same generated data: aging bucket boundaries, days in AR,
  denial rate per payer, top reasons, deadline logic, stored scores, follow-up write-back, LLM cache.
  These tests **drop and recreate schema `ar`**, so they only run against the database named
  in `AR_DEMO_TEST_DSN`.
- **Smoke**: the Streamlit app renders headlessly via `streamlit.testing.AppTest`, and the
  suggestion button works.

The tests are plain `unittest` classes, so `python -m unittest discover -s tests -t .` works too.

## My role

Solo personal project. I scoped the problem from how AR follow-up works in practice, designed the
data model, metric definitions and scoring approach, and reviewed and tested every part. I used an
AI assistant (Claude) as a coding mentor and pair programmer, and I can explain and change any of it.
A medical biller's feedback ("paid claims need the full payment information") shaped the payment-detail work.

## Limits (read before drawing conclusions)

- **Synthetic data.** Distributions (denial rates, pay lags, allowed ratios, filing limits)
  are invented to be plausible, not taken from any real payer. Don't benchmark against them.
- **The weights are a hypothesis, not a validated model.** A real rollout would tune them with
  the team and measure whether the ranking improves collected dollars and missed deadlines.
- **Simplified billing.** One service line per claim; no secondary payers, patient
  responsibility, contractual adjustments (CO-45), 835/837 parsing, or payer-specific rules.
  Real timely-filing and appeal limits vary by contract and state.
- **Payment detail in the web demo.** The live web demo shows ERA/835-style payment lines on partly paid
  claims. Those come from a separate payment-tracking add-on (a `claim_payments` table with 835 balancing
  rules) that is not in this repository yet.
- **Point-in-time.** Ages and deadlines use a fixed as-of date; no scheduled refresh.
- **LLM output can still be wrong** within the guardrails (for example, a plausible but
  incorrect process step). It is a draft for a trained biller.
- **Not production-ready for PHI.** Real data would require a BAA with any model vendor,
  access controls and authentication on the dashboard, audit logging, encryption, and a
  HIPAA review. The dashboard has no login.

## Project layout

```
web-demo/index.html          browser-only replica of the dashboard (live demo)
media/                       walkthrough video and poster
app/streamlit_app.py         dashboard
db/schema.sql                tables + v_open_claims view
sql/                         one analytics query per file
src/ar_demo/                 generator, pipeline, scoring, llm, dashboard_data, cli, db
tests/                       unit, integration, app smoke
docs/SCREENSHOTS_CHECKLIST.md
```
