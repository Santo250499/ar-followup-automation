"""Explainable priority scoring for open AR claims.

Design goals
------------
* **Explainable**: the score is a plain weighted sum. Every factor reports its
  raw input, a 0-1 normalized value, its weight, the points it contributed and
  a one-line reason a biller can read. No black box.
* **Deterministic and testable**: pure functions over a dict row (the shape of
  ``ar.v_open_claims``). No database or LLM needed to score.
* **Single source of truth**: SQL consumers read the stored results from
  ``ar.claim_scores``; the formula lives only here.

Score = age (25) + amount (25) + deadline urgency (30) + denial/status (20)
        - recent-touch penalty (10, if worked in the last 7 days)
clamped to 0-100.

The weights are a starting point for a conversation with the billing team, not
a validated model. See README "Limits".
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

SCORE_VERSION = "v1"

WEIGHTS = {
    "age": 25.0,
    "amount": 25.0,
    "deadline": 30.0,
    "denial": 20.0,
}
RECENT_TOUCH_DAYS = 7
RECENT_TOUCH_PENALTY = 10.0

AGE_CAP_DAYS = 180          # at or beyond this age the age factor is maxed
AMOUNT_FLOOR = 50.0         # log-scaled between $50 (scores 0) ...
AMOUNT_CAP = 25_000.0       # ... and $25k (scores 1), so small balances don't top the list
DEADLINE_FULL_DAYS = 14     # <= 14 days left -> full urgency
DEADLINE_ZERO_DAYS = 90     # >= 90 days left -> no urgency
EXPIRED_DEADLINE_VALUE = 0.5

# How much a denial category deserves attention *now*: quick, correctable
# fixes and appealable denials rank high; low-recovery categories rank low.
DENIAL_CATEGORY_VALUE = {
    "eligibility": 0.90,
    "coding": 0.90,
    "coordination_of_benefits": 0.80,
    "documentation": 0.75,
    "authorization": 0.70,
    "timely_filing": 0.30,
    "duplicate": 0.20,
    "non_covered": 0.15,
}


@dataclass
class Factor:
    name: str
    label: str
    raw: Any
    normalized: float
    weight: float
    points: float
    reason: str


@dataclass
class ScoreResult:
    claim_id: int
    score: float
    version: str
    factors: list[Factor] = field(default_factory=list)

    @property
    def top_reasons(self) -> str:
        """Short 'why' for a worklist column: the two biggest contributors."""
        positive = sorted((f for f in self.factors if f.points > 0),
                          key=lambda f: f.points, reverse=True)
        return " · ".join(f.reason for f in positive[:2])

    def to_json(self) -> dict:
        return {"claim_id": self.claim_id, "score": self.score, "version": self.version,
                "factors": [asdict(f) for f in self.factors]}


# --------------------------------------------------------------------------
# Factor functions: each returns (normalized 0-1, reason)
# --------------------------------------------------------------------------
def age_factor(age_days: int) -> tuple[float, str]:
    v = min(max(age_days, 0) / AGE_CAP_DAYS, 1.0)
    return v, f"{age_days} days since date of service"


def amount_factor(balance: float) -> tuple[float, str]:
    bal = max(float(balance), 0.0)
    if bal <= AMOUNT_FLOOR:
        v = 0.0
    else:
        v = min(math.log(bal / AMOUNT_FLOOR) / math.log(AMOUNT_CAP / AMOUNT_FLOOR), 1.0)
    return v, f"${bal:,.2f} open balance"


def deadline_factor(deadline_type: str, days_to_deadline: int | None) -> tuple[float, str]:
    if deadline_type == "none" or days_to_deadline is None:
        return 0.0, "No filing/appeal clock running (claim is on file with payer)"
    label = "timely filing" if deadline_type == "timely_filing" else "appeal"
    d = int(days_to_deadline)
    if d < 0:
        return (EXPIRED_DEADLINE_VALUE,
                f"{label.capitalize()} deadline passed {-d} days ago: proof of timely "
                f"filing or write-off review")
    if d <= DEADLINE_FULL_DAYS:
        return 1.0, f"{d} days left on {label} deadline"
    if d >= DEADLINE_ZERO_DAYS:
        return 0.0, f"{d} days left on {label} deadline (not urgent)"
    v = 1.0 - (d - DEADLINE_FULL_DAYS) / (DEADLINE_ZERO_DAYS - DEADLINE_FULL_DAYS)
    return v, f"{d} days left on {label} deadline"


def denial_factor(row: Mapping[str, Any]) -> tuple[float, str]:
    status = row["status"]
    since_submit = int(row.get("days_since_submit") or 0)
    avg_pay = int(row.get("avg_days_to_pay") or 30)
    if status == "denied":
        cat = row.get("denial_category") or "coding"
        v = DENIAL_CATEGORY_VALUE.get(cat, 0.5)
        fix = "correctable" if row.get("is_correctable") else "needs appeal/review"
        return v, f"Denied {row.get('denial_code')} ({cat.replace('_', ' ')}, {fix})"
    if status == "partially_paid":
        exp, paid = float(row["expected_amount"]), float(row["paid_amount"])
        pct = 100 * paid / exp if exp else 0
        return 0.60, f"Underpaid: {pct:.0f}% of expected amount received"
    if status == "no_response":
        if since_submit >= 30:
            return 0.50, f"No payer response {since_submit} days after submission"
        return 0.20, f"Submitted {since_submit} days ago, no response yet"
    if status in ("acknowledged", "pending"):
        if since_submit > avg_pay:
            return 0.40, f"In process {since_submit} days (payer averages {avg_pay})"
        return 0.15, f"In process {since_submit} days (within payer's usual {avg_pay})"
    if status == "appealed":
        return 0.25, "Appeal filed: check appeal status"
    return 0.0, f"Status {status}"


def _as_int(v) -> int | None:
    if v is None:
        return None
    try:
        if isinstance(v, float) and math.isnan(v):
            return None
    except TypeError:
        pass
    return int(v)


def score_claim(row: Mapping[str, Any]) -> ScoreResult:
    """Score one open claim. ``row`` uses the column names of ar.v_open_claims."""
    factors: list[Factor] = []

    def add(name, label, raw, nv_reason):
        nv, reason = nv_reason
        w = WEIGHTS[name]
        factors.append(Factor(name, label, raw, round(nv, 4), w, round(nv * w, 2), reason))

    age = int(row["age_days"])
    add("age", "Age", age, age_factor(age))
    bal = float(row["balance"])
    add("amount", "Balance", round(bal, 2), amount_factor(bal))
    dtd = _as_int(row.get("days_to_deadline"))
    add("deadline", "Deadline urgency", dtd, deadline_factor(row["deadline_type"], dtd))
    add("denial", "Denial / status", row.get("denial_code") or row["status"], denial_factor(row))

    since_touch = _as_int(row.get("days_since_touch"))
    touched = (row.get("last_followup_date") is not None
               and since_touch is not None and since_touch < RECENT_TOUCH_DAYS)
    factors.append(Factor(
        "recent_touch", "Recently worked", since_touch, 1.0 if touched else 0.0,
        -RECENT_TOUCH_PENALTY, -RECENT_TOUCH_PENALTY if touched else 0.0,
        f"Worked {since_touch} days ago: snoozed" if touched else "Not worked in the last week",
    ))

    total = round(min(max(sum(f.points for f in factors), 0.0), 100.0), 1)
    return ScoreResult(int(row["claim_id"]), total, SCORE_VERSION, factors)


def score_claims(rows) -> list[ScoreResult]:
    """Score many rows and return them highest priority first (ties: older first)."""
    results = [(score_claim(r), int(r["age_days"])) for r in rows]
    results.sort(key=lambda t: (-t[0].score, -t[1], t[0].claim_id))
    return [r for r, _ in results]
