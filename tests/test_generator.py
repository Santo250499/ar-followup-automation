import unittest
from collections import Counter
from datetime import date

from tests._helpers import AS_OF
from ar_demo.generator import DENIAL_REASONS, generate


class GeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = generate(n_open=500, n_closed=1500, seed=42, as_of=AS_OF)

    def test_counts(self):
        self.assertEqual(len(self.data.open_claims), 500)
        self.assertEqual(len(self.data.claims), 2000)

    def test_deterministic(self):
        again = generate(n_open=500, n_closed=1500, seed=42, as_of=AS_OF)
        self.assertEqual(self.data.claims, again.claims)
        self.assertEqual(self.data.events, again.events)
        other = generate(n_open=500, n_closed=1500, seed=7, as_of=AS_OF)
        self.assertNotEqual(self.data.claims, other.claims)

    def test_ids_unique_and_sequential(self):
        ids = [c["claim_id"] for c in self.data.claims]
        self.assertEqual(ids, list(range(1, len(ids) + 1)))
        self.assertEqual(len({c["claim_number"] for c in self.data.claims}), len(ids))

    def test_date_invariants(self):
        for c in self.data.claims:
            self.assertLessEqual(c["date_of_service"], c["submitted_date"])
            self.assertLess(c["submitted_date"], AS_OF)
            if c["adjudicated_date"]:
                self.assertLess(c["adjudicated_date"], AS_OF)
                self.assertGreaterEqual(c["adjudicated_date"], c["submitted_date"])
        for e in self.data.events:
            self.assertLessEqual(e["event_date"], AS_OF)

    def test_status_invariants(self):
        codes = {d[0] for d in DENIAL_REASONS}
        for c in self.data.claims:
            denied_like = c["status"] in ("denied", "closed_denied", "appealed")
            self.assertEqual(denied_like, c["denial_code"] is not None, c)
            if c["denial_code"]:
                self.assertIn(c["denial_code"], codes)
            self.assertEqual(c["is_open"], c["status"] not in ("paid", "closed_denied"))
            self.assertLessEqual(c["paid_amount"], c["expected_amount"])
            if c["status"] == "partially_paid":
                self.assertGreater(c["paid_amount"], 0)

    def test_open_status_mix_is_varied(self):
        mix = Counter(c["status"] for c in self.data.open_claims)
        for status in ("no_response", "acknowledged", "pending", "denied",
                       "partially_paid", "appealed"):
            self.assertGreater(mix[status], 10, status)

    def test_every_claim_has_a_submission_event(self):
        submitted = {e["claim_id"] for e in self.data.events if e["event_type"] == "submitted"}
        self.assertEqual(submitted, {c["claim_id"] for c in self.data.claims})

    def test_first_decision_exists_for_adjudicated_claims(self):
        decided = {e["claim_id"] for e in self.data.events
                   if e["event_type"] in ("denied", "paid", "partial_payment")}
        for c in self.data.claims:
            self.assertEqual(c["adjudicated_date"] is not None, c["claim_id"] in decided)

    def test_obviously_synthetic_identifiers(self):
        for p in self.data.payers:
            self.assertIn("555-01", p["phone"])
            self.assertTrue(p["portal_url"].endswith(".example"))
        for pt in self.data.patients:
            self.assertTrue(pt["patient_id"].startswith("PT-"))
            self.assertTrue(pt["member_id"].startswith("SYNM-"))
            self.assertEqual(set(pt), {"patient_id", "member_id", "birth_year"})  # no names/addresses

    def test_as_of_defaults_to_today(self):
        d = generate(n_open=5, n_closed=5)
        self.assertEqual(d.as_of, date.today())


if __name__ == "__main__":
    unittest.main()
