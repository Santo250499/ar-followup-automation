# AR Follow-up Automation (medical billing)

> **Personal portfolio demo. Synthetic data only.** No real patients, payers or PHI.

**Live demo:** https://nts-ar-followup-demo.vercel.app
**Walkthrough video (84 s, captions, no sound):** [watch on the portfolio](https://tanvirmannan.vercel.app/projects/ar-followup-automation#screenshots) · [download MP4](media/walkthrough.mp4)

[![AR Follow-up Automation walkthrough](media/walkthrough-poster.jpg)](https://tanvirmannan.vercel.app/projects/ar-followup-automation#screenshots)

**Also on:** [NTS AI Lab](https://ntsailab.com/demos/ar-followup-automation) · [Portfolio case study](https://tanvirmannan.vercel.app/projects/ar-followup-automation)

## The problem

A billing team can have hundreds of unpaid insurance claims. Working them oldest-first misses claims that are close to a timely-filing or appeal deadline, and high-value denials that are easy to fix.

## What the automation does

Every night the pipeline:

1. **Ingests** open claims (837-style) and remittances (ERA/835) into PostgreSQL in one transaction.
2. **Validates** payment rules in the database: a claim can't be marked paid without a payment line, and payer lines must balance like an 835 (billed = paid + CO + PR + OA).
3. **Analyses** AR health with SQL: days in AR, aging buckets, denial rate by payer, top denial reasons.
4. **Scores** every open claim 0–100 so the biller can see why it ranks where it does.
5. **Suggests** a next action from 11 allowed actions and drafts a payer-call script (LLM with guardrails, rule-based fallback).
6. **Delivers** a ranked worklist. The biller logs each call, and logged claims are snoozed.

## Scoring

| Part | Max points | Based on |
|---|---|---|
| Age | 30 | Days since submission (full points at 120+) |
| Balance | 25 | Outstanding amount, log-scaled with a floor |
| Deadline | 30 | Days left before the timely-filing or appeal limit |
| Denial / status type | 15 | Fixable coding errors score highest; timely-filing denials lowest |
| Snooze | −15 | Claim worked in the last 3 days |

Claims past their deadline are sent to write-off review instead of being ranked.

## Guardrails on the AI step

- The model only sees payer, codes, dates and amounts — never names or member IDs.
- It must choose one of 11 allowed actions; anything else is rejected.
- Any dollar amount in a draft that isn't on the claim fails the check.
- With no API key, or when a check fails, rule-based suggestions are used.
- Nothing is sent to a payer automatically.

## What's in this repository

`media/` holds the walkthrough video and its poster image.

`index.html` is the web demo: one self-contained page that generates 500 synthetic claims in the browser (fixed seed, as-of 1 Nov 2026) and rebuilds the dashboard with the same scoring and next-action rules as the full project. Open it in any browser — no build step, no keys.

The full Python + PostgreSQL + Streamlit project (schema and payment migration, synthetic data generator, SQL analytics, LLM module, CLI and pytest suite) will be added to this repository.

## Tech stack

PostgreSQL · SQL · Python · Streamlit · Claude API · pytest · HTML/JavaScript (web demo) · Vercel

## My role

I designed the workflow from a biller's point of view, defined the data model and payment rules (including a medical biller's feedback on capturing full ERA payment detail) and set the scoring logic. The implementation was built with an AI coding assistant, and I reviewed it.

## Limits

- All data is synthetic. Scoring weights are an unvalidated starting point and would be tuned with a real team's outcomes.
- Not a production system and not used on real claims.

— Md Tanvir Mannan · [NTS AI Lab](https://ntsailab.com)
