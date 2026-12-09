# Screenshots checklist

Capture these for the README or portfolio. Use the default data (`make init`, seed 42) so
the numbers are reproducible, at a 1440px-wide browser window, light theme.
Save as `docs/screenshots/NN-name.png`.

**Every screenshot must show the yellow "PERSONAL DEMO — SYNTHETIC DATA ONLY" banner**,
or a caption that says so. Crop nothing that would hide it.

## Before you start
- [ ] `make init` just ran (fresh scores, no stray follow-ups from testing)
- [ ] Browser zoom 100%, sidebar expanded
- [ ] Decide LLM on or off. If on, take one shot each way so readers see the fallback works
- [ ] No API keys, terminal history or personal bookmarks visible

## Overview tab
- [ ] **01-overview-kpis**: the five KPI tiles (Open AR, Open claims, Days in AR, AR > 90 days, Deadlines ≤ 14 days with the "missed" delta)
- [ ] **02-aging**: aging bar chart and "Days in AR by payer" side by side
- [ ] **03-aging-by-payer**: payer × bucket table (shows where old money sits)

## Denials tab
- [ ] **04-denial-rate**: denial rate by payer with the dashed all-payer line; hover one bar to show the tooltip
- [ ] **05-top-reasons**: top denial reasons chart and table (code, category, correctable, still-open $)
- [ ] Optional: same tab with the lookback slider at 90 days, to show the parameter works

## Priority worklist tab
- [ ] **06-worklist**: top of the ranked list with the score bar and the "Why it ranks here" column readable
- [ ] **07-worklist-filtered**: filtered to one payer + Denied (shows the filters)
- [ ] **08-batch-suggestions**: after "Draft next action + call script for top 5", one expander opened

## Claim detail tab
- [ ] **09-score-breakdown**: the #1 claim: metrics row, factor bar chart and factor table with reasons
- [ ] **10-timeline**: the event timeline for the same claim
- [ ] **11-suggestion**: next action, rationale, numbered call script, "Have ready", "Escalate if", and the source label (LLM or rules_fallback)
- [ ] **12-snooze**: after logging a follow-up: the success message, and the same claim now lower in the worklist with "Worked 0 days ago: snoozed" (before/after pair is the most convincing)
- [ ] Optional: a claim with a missed deadline (negative days) to show the "proof of timely filing or write-off review" reason

## Supporting shots
- [ ] **13-tests**: terminal running `pytest -q` with the integration DSN set, showing all passing and no skips
- [ ] **14-sql**: one SQL file in the editor (e.g. `sql/denial_rate_by_payer.sql`) next to its output
- [ ] **15-cli**: `python -m ar_demo.cli suggest --n 2` output

## After capturing
- [ ] Check each image for anything that looks like real data (it shouldn't, but look)
- [ ] Add 3-4 of the best to the README, each with a one-line caption ending "(synthetic data)"
