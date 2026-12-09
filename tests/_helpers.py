"""Shared test helpers. Tests are plain unittest classes so they run under
both `pytest` and `python -m unittest`."""
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

AS_OF = date(2026, 10, 26)


def test_dsn():
    """Integration tests only run against an explicitly named, disposable database."""
    return os.environ.get("AR_DEMO_TEST_DSN")


def have_psycopg():
    try:
        import psycopg  # noqa: F401
        return True
    except ImportError:
        return False


def make_row(**over):
    """A v_open_claims-shaped row with sensible defaults for scoring tests."""
    row = dict(
        claim_id=1, claim_number="SYN-2026-000001", status="denied", denial_code="CO-16",
        denial_category="coding", denial_description="Claim is missing information",
        is_correctable=True, age_days=60, balance=1000.0, billed_amount=1600.0,
        expected_amount=1000.0, paid_amount=0.0, deadline_type="appeal",
        days_to_deadline=45, days_since_submit=55, days_since_touch=30,
        last_followup_date=None, avg_days_to_pay=30, payer_name="Northwind Health Plan",
        payer_type="Commercial", cpt_code="99214", date_of_service="2026-08-27",
        submitted_date="2026-08-29", adjudicated_date="2026-09-25", deadline_date="2026-12-10",
        followup_count=0, member_id="SYNM-ABCDEF12",
    )
    row.update(over)
    return row
