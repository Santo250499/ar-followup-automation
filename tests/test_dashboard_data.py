import unittest

import pandas as pd

from tests._helpers import make_row
from ar_demo import dashboard_data as dd
from ar_demo.scoring import score_claim


class DashboardDataTests(unittest.TestCase):
    def test_why_text_uses_top_two_positive_factors(self):
        bd = score_claim(make_row(days_to_deadline=3, age_days=170)).to_json()
        why = dd.why_text(bd)
        self.assertEqual(why.count(" · "), 1)
        self.assertIn("days left on appeal deadline", why)
        self.assertEqual(dd.why_text(None), "")

    def test_factor_table(self):
        ft = dd.factor_table(score_claim(make_row()).to_json())
        self.assertEqual(list(ft.columns),
                         ["Factor", "Input", "Normalized (0-1)", "Weight", "Points", "Why"])
        self.assertEqual(len(ft), 5)

    def test_filter_worklist(self):
        df = pd.DataFrame({
            "payer_name": ["A", "B", "A"], "status_label": ["Denied", "Pending", "Pending"],
            "aging_bucket": ["0-30", "31-60", "180+"], "score": [80.0, 50.0, None]})
        self.assertEqual(len(dd.filter_worklist(df)), 3)
        self.assertEqual(len(dd.filter_worklist(df, payers=["A"])), 2)
        self.assertEqual(len(dd.filter_worklist(df, statuses=["Pending"], min_score=40)), 1)
        self.assertEqual(len(dd.filter_worklist(df, buckets=["180+"], min_score=1)), 0)


if __name__ == "__main__":
    unittest.main()
