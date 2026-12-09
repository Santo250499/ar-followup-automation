"""Synthetic medical-billing data generator.

Everything here is invented: payer names are fictional, phone numbers use the
reserved 555-01xx range, URLs use the reserved ``.example`` TLD, and patients
are pseudonymous IDs with a birth year only. Denial codes follow the public
CARC code list, with our own short descriptions.

The generator is deterministic for a given ``seed`` and ``as_of`` date, which
is what makes the SQL tests reproducible.

Why closed claims too? Denial rate and days-in-AR need history (adjudicated
claims and recent charges), not just the open worklist. By default we create
500 open claims plus 1,500 closed claims from the past year.
"""
from __future__ import annotations

import argparse
import csv
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

# --------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------
# (payer_id, name, type, timely_filing_days, appeal_window_days,
#  avg_days_to_pay, first_pass_denial_rate, allowed_ratio)
PAYERS = [
    ("NWH",  "Northwind Health Plan",          "Commercial",         90, 180, 21, 0.12, 0.62),
    ("BWM",  "Bluewater Mutual",               "Commercial",        180, 180, 28, 0.09, 0.66),
    ("CVH",  "Cedar Valley Health",            "Commercial",         90,  90, 35, 0.18, 0.58),
    ("MCR",  "Medicare (Synthetic MAC)",       "Medicare",          365, 120, 16, 0.08, 0.45),
    ("MCD",  "State Medicaid (Synthetic)",     "Medicaid",          120,  90, 45, 0.22, 0.35),
    ("SMA",  "Summit Medicare Advantage",      "Medicare Advantage",180,  60, 30, 0.16, 0.50),
    ("IWC",  "Ironclad Workers Comp",          "Workers Comp",      120,  90, 50, 0.20, 0.75),
]

PROVIDERS = [
    ("PRV01", "Synthetic Family Medicine Group", "Family Medicine"),
    ("PRV02", "Synthetic Orthopedic Associates", "Orthopedics"),
    ("PRV03", "Synthetic Cardiology Clinic",     "Cardiology"),
    ("PRV04", "Synthetic Imaging Center",        "Radiology"),
    ("PRV05", "Synthetic GI Specialists",        "Gastroenterology"),
    ("PRV06", "Synthetic Rehab & PT",            "Physical Therapy"),
]

# (cpt, typical billed charge, weight, providers that bill it)
CPT_CODES = [
    ("99213",   150, 18, ["PRV01", "PRV03", "PRV05"]),
    ("99214",   225, 14, ["PRV01", "PRV02", "PRV03", "PRV05"]),
    ("99204",   320,  6, ["PRV01", "PRV02", "PRV03"]),
    ("36415",    18,  8, ["PRV01", "PRV03"]),
    ("80053",    48,  7, ["PRV01", "PRV03"]),
    ("93000",    65,  6, ["PRV03"]),
    ("97110",    95, 10, ["PRV06"]),
    ("71046",   125,  6, ["PRV04"]),
    ("70553",  2600,  4, ["PRV04"]),
    ("45378",  1850,  5, ["PRV05"]),
    ("29881",  4600,  3, ["PRV02"]),
    ("27447", 28500,  1, ["PRV02"]),
]

# (code, description, category, is_correctable, typical_action, relative frequency)
DENIAL_REASONS = [
    ("CO-16",  "Claim is missing information or has a billing error",
     "coding", True,  "Fix the missing/invalid field and send a corrected claim", 16),
    ("CO-27",  "Expenses incurred after coverage ended",
     "eligibility", True, "Re-verify eligibility; bill the correct payer or the patient", 9),
    ("CO-31",  "Patient cannot be identified as our insured",
     "eligibility", True, "Correct member ID / demographics and resubmit", 7),
    ("CO-197", "Precertification/authorization absent",
     "authorization", False, "Request retro-authorization or appeal with clinical notes", 12),
    ("CO-15",  "Authorization number missing or invalid",
     "authorization", True, "Add the valid auth number and send a corrected claim", 6),
    ("CO-50",  "Not deemed medically necessary by the payer",
     "documentation", False, "Appeal with medical records and a letter of medical necessity", 10),
    ("CO-252", "Additional documentation/attachment required",
     "documentation", True, "Send the requested records/attachment", 6),
    ("CO-11",  "Diagnosis inconsistent with the procedure",
     "coding", True, "Coding review; correct ICD-10/CPT linkage and resubmit", 8),
    ("CO-4",   "Procedure code inconsistent with modifier, or modifier missing",
     "coding", True, "Coding review; correct the modifier and resubmit", 7),
    ("CO-22",  "May be covered by another payer (coordination of benefits)",
     "coordination_of_benefits", True, "Confirm primary/secondary order and bill primary first", 8),
    ("CO-18",  "Exact duplicate claim/service",
     "duplicate", False, "Confirm the original claim's status; usually no rebill", 5),
    ("CO-29",  "Time limit for filing has expired",
     "timely_filing", False, "Appeal only with proof of timely filing; otherwise write-off review", 3),
    ("CO-96",  "Non-covered charge",
     "non_covered", False, "Check for ABN/waiver; bill patient or write off per policy", 3),
]

OPEN_STATUS_MIX = [
    ("no_response", 0.20), ("acknowledged", 0.16), ("pending", 0.18),
    ("denied", 0.28), ("partially_paid", 0.10), ("appealed", 0.08),
]


@dataclass
class GeneratedData:
    as_of: date
    seed: int
    payers: list[dict] = field(default_factory=list)
    providers: list[dict] = field(default_factory=list)
    patients: list[dict] = field(default_factory=list)
    denial_reasons: list[dict] = field(default_factory=list)
    claims: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)

    @property
    def open_claims(self) -> list[dict]:
        return [c for c in self.claims if c["is_open"]]


def _weighted(rng: random.Random, pairs):
    items, weights = zip(*pairs)
    return rng.choices(items, weights=weights, k=1)[0]


def _money(x: float) -> float:
    return round(max(x, 1.0), 2)


class _Builder:
    def __init__(self, seed: int, as_of: date):
        self.rng = random.Random(seed)
        self.as_of = as_of
        self.payer_by_id = {p[0]: p for p in PAYERS}
        self.denial_codes = [(d[0], d[5]) for d in DENIAL_REASONS]
        self.cpt_pairs = [((c[0], c[1], c[3]), c[2]) for c in CPT_CODES]

    # ---- small helpers ----------------------------------------------------
    def pick_payer(self):
        # Commercial and Medicare dominate a typical outpatient mix.
        return _weighted(self.rng, [("NWH", 18), ("BWM", 16), ("CVH", 10), ("MCR", 22),
                                    ("MCD", 14), ("SMA", 14), ("IWC", 6)])

    def pick_service(self):
        cpt, base, provs = _weighted(self.rng, self.cpt_pairs)
        billed = _money(base * math.exp(self.rng.gauss(0, 0.15)))
        return cpt, self.rng.choice(provs), billed

    def pick_denial(self, payer_id: str) -> str:
        code = _weighted(self.rng, self.denial_codes)
        # Long timely-filing windows make CO-29 rare for Medicare.
        if code == "CO-29" and self.payer_by_id[payer_id][3] >= 365:
            code = "CO-16"
        return code

    def pay_lag(self, payer_id: str) -> int:
        avg = self.payer_by_id[payer_id][5]
        return max(7, int(self.rng.gauss(avg, avg * 0.3)))


def generate(n_open: int = 500, n_closed: int = 1500, seed: int = 42,
             as_of: date | None = None, n_patients: int = 400) -> GeneratedData:
    """Build a full synthetic dataset. Deterministic for (seed, as_of)."""
    as_of = as_of or date.today()
    b = _Builder(seed, as_of)
    rng = b.rng
    data = GeneratedData(as_of=as_of, seed=seed)

    data.payers = [
        dict(payer_id=p[0], payer_name=p[1], payer_type=p[2], timely_filing_days=p[3],
             appeal_window_days=p[4], avg_days_to_pay=p[5],
             phone=f"1-800-555-01{i:02d}",
             portal_url=f"https://provider.{p[1].split()[0].lower()}.example")
        for i, p in enumerate(PAYERS)
    ]
    data.providers = [dict(provider_id=p[0], provider_name=p[1], specialty=p[2]) for p in PROVIDERS]
    data.patients = [
        dict(patient_id=f"PT-{i:05d}", member_id=f"SYNM-{rng.getrandbits(32):08X}",
             birth_year=rng.randint(1938, 2020))
        for i in range(1, n_patients + 1)
    ]
    data.denial_reasons = [
        dict(denial_code=d[0], description=d[1], category=d[2], is_correctable=d[3],
             typical_action=d[4])
        for d in DENIAL_REASONS
    ]

    raw: list[tuple[dict, list[dict]]] = []
    for _ in range(n_open):
        raw.append(_make_open_claim(b, data))
    for _ in range(n_closed):
        raw.append(_make_closed_claim(b, data))

    # Stable, human-friendly ordering of IDs: by submission date.
    raw.sort(key=lambda ce: (ce[0]["submitted_date"], ce[0]["date_of_service"], ce[0]["billed_amount"]))
    for i, (claim, events) in enumerate(raw, start=1):
        claim["claim_id"] = i
        claim["claim_number"] = f"SYN-{claim['submitted_date'].year}-{i:06d}"
        for ev in events:
            ev["claim_id"] = i
        data.claims.append(claim)
        data.events.extend(sorted(events, key=lambda e: e["event_date"]))
    return data


def _base_claim(b: _Builder, data: GeneratedData, dos: date) -> dict:
    payer_id = b.pick_payer()
    cpt, provider_id, billed = b.pick_service()
    allowed_ratio = b.payer_by_id[payer_id][7]
    expected = _money(billed * allowed_ratio * b.rng.uniform(0.92, 1.05))
    submit_lag = b.rng.choice([1, 1, 2, 2, 3, 4, 5, 7, 10, 14])
    return dict(
        patient_id=b.rng.choice(data.patients)["patient_id"],
        provider_id=provider_id, payer_id=payer_id, cpt_code=cpt,
        date_of_service=dos, submitted_date=dos + timedelta(days=submit_lag),
        billed_amount=billed, expected_amount=expected, paid_amount=0.0,
        denial_code=None, adjudicated_date=None, last_followup_date=None,
        followup_count=0,
    )


def _ev(event_date, event_type, amount=None, denial_code=None, note=None) -> dict:
    return dict(event_date=event_date, event_type=event_type,
                amount=amount, denial_code=denial_code, note=note)


def _add_followups(b: _Builder, claim: dict, events: list[dict], start: date, end: date):
    """Sprinkle 0-3 follow-up calls between start and end (inclusive)."""
    span = (end - start).days
    if span < 10:
        return
    n = b.rng.choices([0, 1, 2, 3], weights=[45, 30, 17, 8])[0]
    days = sorted(b.rng.sample(range(5, span + 1), k=min(n, max(span - 4, 0))))
    for d in days:
        events.append(_ev(start + timedelta(days=d), "followup_call",
                          note="Synthetic follow-up: called payer for status"))
    if days:
        claim["last_followup_date"] = start + timedelta(days=days[-1])
        claim["followup_count"] = len(days)


def _make_open_claim(b: _Builder, data: GeneratedData) -> tuple[dict, list[dict]]:
    rng, as_of = b.rng, b.as_of
    status = _weighted(rng, OPEN_STATUS_MIX)

    for _attempt in range(200):
        # Age from date of service: most AR is young, with a long tail.
        # (Claims that are too young for their status are rejected below.)
        age = int(min(rng.expovariate(1 / 75), 420))
        if status == "no_response" and age < 15:
            continue                                        # silence is only notable after a while
        dos = as_of - timedelta(days=age)
        claim = _base_claim(b, data, dos)
        if claim["submitted_date"] >= as_of:
            continue
        lag = b.pay_lag(claim["payer_id"])
        adj = claim["submitted_date"] + timedelta(days=lag)
        if status in ("denied", "partially_paid", "appealed") and adj >= as_of:
            continue
        break
    else:  # pragma: no cover - extremely unlikely with the ranges above
        raise RuntimeError("could not place claim dates")

    events = [_ev(claim["submitted_date"], "submitted", claim["billed_amount"])]
    sub = claim["submitted_date"]
    if status != "no_response":
        events.append(_ev(sub + timedelta(days=rng.randint(1, 3)), "acknowledged"))

    if status in ("denied", "appealed"):
        code = b.pick_denial(claim["payer_id"])
        claim.update(denial_code=code, adjudicated_date=adj)
        events.append(_ev(adj, "denied", denial_code=code))
        if status == "appealed":
            appeal_day = adj + timedelta(days=rng.randint(5, 40))
            if appeal_day >= as_of:
                appeal_day = as_of - timedelta(days=1)
            appeal_day = max(appeal_day, adj)
            events.append(_ev(appeal_day, "appeal_filed", note="Synthetic appeal with records"))
            claim["last_followup_date"] = appeal_day
            claim["followup_count"] = 1
        else:
            _add_followups(b, claim, events, adj, as_of - timedelta(days=1))
    elif status == "partially_paid":
        paid = round(claim["expected_amount"] * rng.uniform(0.35, 0.8), 2)
        claim.update(paid_amount=paid, adjudicated_date=adj)
        events.append(_ev(adj, "partial_payment", amount=paid,
                          note="Paid below contracted rate (possible underpayment)"))
        _add_followups(b, claim, events, adj, as_of - timedelta(days=1))
    else:
        _add_followups(b, claim, events, sub, as_of - timedelta(days=1))

    claim.update(status=status, is_open=True)
    return claim, events


def _make_closed_claim(b: _Builder, data: GeneratedData) -> tuple[dict, list[dict]]:
    rng, as_of = b.rng, b.as_of
    for _attempt in range(200):
        dos = as_of - timedelta(days=rng.randint(20, 365))
        claim = _base_claim(b, data, dos)
        adj = claim["submitted_date"] + timedelta(days=b.pay_lag(claim["payer_id"]))
        if adj < as_of:
            break
    else:  # pragma: no cover
        raise RuntimeError("could not place closed claim dates")

    payer = b.payer_by_id[claim["payer_id"]]
    events = [_ev(claim["submitted_date"], "submitted", claim["billed_amount"]),
              _ev(claim["submitted_date"] + timedelta(days=rng.randint(1, 3)), "acknowledged")]
    claim["adjudicated_date"] = adj

    if rng.random() < payer[6]:                       # first pass denied
        code = b.pick_denial(claim["payer_id"])
        events.append(_ev(adj, "denied", denial_code=code))
        recovered = rng.random() < 0.6 and code not in ("CO-18", "CO-29", "CO-96")
        final_day = min(adj + timedelta(days=rng.randint(14, 60)), as_of - timedelta(days=1))
        final_day = max(final_day, adj)
        if recovered:
            events.append(_ev(final_day, "resubmitted", note="Corrected claim / appeal"))
            claim.update(status="paid", paid_amount=claim["expected_amount"])
            events.append(_ev(final_day, "paid", amount=claim["expected_amount"]))
        else:
            claim.update(status="closed_denied", denial_code=code)
            events.append(_ev(final_day, "note", note="Closed: adjustment/write-off (synthetic)"))
    else:
        claim.update(status="paid", paid_amount=claim["expected_amount"])
        events.append(_ev(adj, "paid", amount=claim["expected_amount"]))

    claim["is_open"] = False
    return claim, events


# --------------------------------------------------------------------------
# CSV export (handy for inspecting the data without Postgres)
# --------------------------------------------------------------------------
TABLE_ORDER = ["payers", "providers", "patients", "denial_reasons", "claims", "events"]


def write_csvs(data: GeneratedData, out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in TABLE_ORDER:
        rows = getattr(data, name)
        path = out / f"{name}.csv"
        with path.open("w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        paths.append(path)
    return paths


def main(argv=None):
    ap = argparse.ArgumentParser(description="Generate synthetic AR data to CSV (demo only).")
    ap.add_argument("--open", type=int, default=500)
    ap.add_argument("--closed", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--as-of", type=date.fromisoformat, default=None)
    ap.add_argument("--out", default="data/synthetic")
    args = ap.parse_args(argv)
    data = generate(args.open, args.closed, args.seed, args.as_of)
    for p in write_csvs(data, args.out):
        print("wrote", p)


if __name__ == "__main__":
    main()
