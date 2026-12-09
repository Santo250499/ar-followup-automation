import unittest

from tests._helpers import make_row
from ar_demo import scoring
from ar_demo.scoring import WEIGHTS, score_claim, score_claims


def pts(result, name):
    return next(f.points for f in result.factors if f.name == name)


class FactorTests(unittest.TestCase):
    def test_age_caps(self):
        self.assertEqual(scoring.age_factor(0)[0], 0)
        self.assertEqual(scoring.age_factor(90)[0], 0.5)
        self.assertEqual(scoring.age_factor(400)[0], 1.0)

    def test_amount_floor_and_cap(self):
        self.assertEqual(scoring.amount_factor(20)[0], 0.0)
        self.assertEqual(scoring.amount_factor(50)[0], 0.0)
        self.assertEqual(scoring.amount_factor(25_000)[0], 1.0)
        self.assertEqual(scoring.amount_factor(1_000_000)[0], 1.0)
        self.assertLess(scoring.amount_factor(500)[0], scoring.amount_factor(5_000)[0])

    def test_deadline_curve(self):
        f = scoring.deadline_factor
        self.assertEqual(f("none", None)[0], 0.0)
        self.assertEqual(f("appeal", 0)[0], 1.0)
        self.assertEqual(f("appeal", 14)[0], 1.0)
        self.assertEqual(f("appeal", 90)[0], 0.0)
        self.assertAlmostEqual(f("appeal", 52)[0], 0.5)
        self.assertEqual(f("timely_filing", -5)[0], scoring.EXPIRED_DEADLINE_VALUE)
        self.assertIn("passed 5 days ago", f("timely_filing", -5)[1])

    def test_denial_categories(self):
        hi = scoring.denial_factor(make_row(denial_category="eligibility"))[0]
        lo = scoring.denial_factor(make_row(denial_category="duplicate", denial_code="CO-18"))[0]
        self.assertGreater(hi, lo)

    def test_status_signals(self):
        f = lambda **kw: scoring.denial_factor(make_row(**kw))[0]
        self.assertGreater(f(status="no_response", days_since_submit=45),
                           f(status="no_response", days_since_submit=10))
        self.assertGreater(f(status="pending", days_since_submit=60, avg_days_to_pay=30),
                           f(status="pending", days_since_submit=10, avg_days_to_pay=30))
        self.assertEqual(f(status="partially_paid", paid_amount=400.0), 0.60)


class ScoreTests(unittest.TestCase):
    def test_score_is_sum_of_points_and_bounded(self):
        r = score_claim(make_row())
        self.assertAlmostEqual(r.score, round(sum(f.points for f in r.factors), 1), places=1)
        self.assertTrue(0 <= r.score <= 100)
        self.assertEqual(sum(WEIGHTS.values()), 100)

    def test_every_factor_explains_itself(self):
        r = score_claim(make_row())
        self.assertEqual([f.name for f in r.factors],
                         ["age", "amount", "deadline", "denial", "recent_touch"])
        for f in r.factors:
            self.assertTrue(f.reason)
            self.assertAlmostEqual(f.points, round(f.normalized * f.weight, 2), places=2)

    def test_monotonic_in_each_driver(self):
        base = score_claim(make_row()).score
        self.assertGreater(score_claim(make_row(age_days=150)).score, base)
        self.assertGreater(score_claim(make_row(balance=9000.0)).score, base)
        self.assertGreater(score_claim(make_row(days_to_deadline=10)).score, base)

    def test_recent_touch_penalty(self):
        fresh = score_claim(make_row(last_followup_date="2026-10-24", days_since_touch=2))
        stale = score_claim(make_row(last_followup_date="2026-09-01", days_since_touch=55))
        self.assertEqual(pts(fresh, "recent_touch"), -scoring.RECENT_TOUCH_PENALTY)
        self.assertEqual(pts(stale, "recent_touch"), 0)
        self.assertAlmostEqual(stale.score - fresh.score, scoring.RECENT_TOUCH_PENALTY, places=1)

    def test_never_negative(self):
        r = score_claim(make_row(status="pending", deadline_type="none", days_to_deadline=None,
                                 age_days=1, balance=10.0, days_since_submit=1,
                                 last_followup_date="2026-10-25", days_since_touch=1))
        self.assertEqual(r.score, 0.0)

    def test_handles_nan_deadline(self):
        r = score_claim(make_row(deadline_type="none", days_to_deadline=float("nan")))
        self.assertEqual(pts(r, "deadline"), 0)

    def test_top_reasons_and_json(self):
        r = score_claim(make_row(days_to_deadline=5, age_days=170))
        self.assertIn("days left on appeal deadline", r.top_reasons)
        j = r.to_json()
        self.assertEqual(j["version"], scoring.SCORE_VERSION)
        self.assertEqual(len(j["factors"]), 5)

    def test_score_claims_sorted(self):
        rows = [make_row(claim_id=i, age_days=a) for i, a in enumerate([10, 200, 90], 1)]
        out = score_claims(rows)
        self.assertEqual([r.claim_id for r in out], [2, 3, 1])


if __name__ == "__main__":
    unittest.main()
