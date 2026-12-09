"""SQL tests against a real Postgres.

Every analytics query is cross-checked against an independent Python
calculation over the same generated data, so a wrong JOIN or an off-by-one
bucket boundary fails loudly.

Runs only when AR_DEMO_TEST_DSN points to a DISPOSABLE database: the tests
drop and recreate schema "ar" there.
"""
import unittest
from collections import defaultdict

from tests._helpers import AS_OF, have_psycopg, test_dsn
from ar_demo import db, pipeline
from ar_demo.scoring import score_claim

BUCKETS = [("0-30", 30), ("31-60", 60), ("61-90", 90), ("91-120", 120), ("121-180", 180)]


def bucket(age):
    for name, hi in BUCKETS:
        if age <= hi:
            return name
    return "180+"


@unittest.skipUnless(test_dsn() and have_psycopg(),
                     "set AR_DEMO_TEST_DSN to a disposable Postgres DB (and install psycopg)")
class SQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(test_dsn())
        cls.data = pipeline.init_db(cls.conn, n_open=500, n_closed=1500, seed=42, as_of=AS_OF)
        cls.open = cls.data.open_claims
        cls.payer = {p["payer_id"]: p for p in cls.data.payers}

    def q(self, name, params=None):
        return db.query_named(self.conn, name, params)

    # ---- KPIs / days in AR --------------------------------------------
    def test_kpis(self):
        k = self.q("kpis").iloc[0]
        open_ar = sum(c["expected_amount"] - c["paid_amount"] for c in self.open)
        self.assertEqual(int(k["open_claims"]), 500)
        self.assertAlmostEqual(float(k["open_ar"]), open_ar, places=1)
        self.assertEqual(int(k["open_denied_claims"]),
                         sum(c["status"] == "denied" for c in self.open))

    def test_days_in_ar(self):
        r = self.q("days_in_ar").iloc[0]
        open_ar = sum(c["expected_amount"] - c["paid_amount"] for c in self.open)
        charges = sum(c["expected_amount"] for c in self.data.claims
                      if 0 <= (AS_OF - c["date_of_service"]).days < 90)
        self.assertAlmostEqual(float(r["days_in_ar"]), round(open_ar / (charges / 90), 1), places=1)

    def test_days_in_ar_by_payer_covers_every_payer(self):
        df = self.q("days_in_ar_by_payer")
        self.assertEqual(set(df["payer_id"]), set(self.payer))
        self.assertAlmostEqual(df["open_ar"].sum(), float(self.q("kpis")["open_ar"].iloc[0]), places=1)

    # ---- Aging -----------------------------------------------------------
    def test_aging_buckets_match_python(self):
        df = self.q("aging_buckets").set_index("bucket")
        self.assertEqual(list(df.index), ["0-30", "31-60", "61-90", "91-120", "121-180", "180+"])
        exp_n, exp_bal = defaultdict(int), defaultdict(float)
        for c in self.open:
            b = bucket((AS_OF - c["date_of_service"]).days)
            exp_n[b] += 1
            exp_bal[b] += c["expected_amount"] - c["paid_amount"]
        for b in df.index:
            self.assertEqual(int(df.loc[b, "claims"]), exp_n[b], b)
            self.assertAlmostEqual(float(df.loc[b, "balance"]), exp_bal[b], places=1)
        self.assertAlmostEqual(df["pct_of_ar"].sum(), 100.0, delta=0.3)

    def test_aging_by_payer_totals(self):
        df = self.q("aging_by_payer").fillna(0)
        cols = ["0-30", "31-60", "61-90", "91-120", "121-180", "180+"]
        for _, r in df.iterrows():
            self.assertAlmostEqual(sum(r[c] for c in cols), r["total"], places=1)

    # ---- Denials ---------------------------------------------------------
    def first_decisions(self):
        first = {}
        for e in self.data.events:  # events are date-ordered per claim
            if e["event_type"] in ("denied", "paid", "partial_payment") and e["claim_id"] not in first:
                first[e["claim_id"]] = e
        return first

    def test_denial_rate_by_payer_matches_python(self):
        lookback = 365
        claims = {c["claim_id"]: c for c in self.data.claims}
        n, d = defaultdict(int), defaultdict(int)
        for cid, e in self.first_decisions().items():
            if (AS_OF - e["event_date"]).days < lookback:
                pid = claims[cid]["payer_id"]
                n[pid] += 1
                d[pid] += e["event_type"] == "denied"
        df = self.q("denial_rate_by_payer", {"lookback_days": lookback}).set_index("payer_id")
        for pid in self.payer:
            self.assertEqual(int(df.loc[pid, "adjudicated_claims"]), n[pid], pid)
            self.assertEqual(int(df.loc[pid, "denied_claims"]), d[pid], pid)
            self.assertAlmostEqual(float(df.loc[pid, "denial_rate_pct"]),
                                   round(100 * d[pid] / n[pid], 1), places=1)
        self.assertEqual(int(df.loc["ALL", "adjudicated_claims"]), sum(n.values()))
        self.assertEqual(df.index[-1], "ALL")

    def test_denial_rate_lookback_shrinks_denominator(self):
        full = self.q("denial_rate_by_payer", {"lookback_days": 365}).set_index("payer_id")
        short = self.q("denial_rate_by_payer", {"lookback_days": 60}).set_index("payer_id")
        self.assertLess(short.loc["ALL", "adjudicated_claims"], full.loc["ALL", "adjudicated_claims"])

    def test_top_denial_reasons(self):
        df = self.q("top_denial_reasons", {"lookback_days": 365, "limit": 5})
        self.assertEqual(len(df), 5)
        self.assertTrue(df["denials"].is_monotonic_decreasing)
        counts = defaultdict(int)
        for e in self.data.events:
            if e["event_type"] == "denied" and (AS_OF - e["event_date"]).days < 365:
                counts[e["denial_code"]] += 1
        for _, r in df.iterrows():
            self.assertEqual(int(r["denials"]), counts[r["denial_code"]])
        open_by_code = defaultdict(int)
        for c in self.open:
            if c["status"] == "denied":
                open_by_code[c["denial_code"]] += 1
        for _, r in df.iterrows():
            self.assertEqual(int(r["still_open_claims"]), open_by_code[r["denial_code"]])

    # ---- Deadlines -------------------------------------------------------
    def test_deadline_logic_in_view(self):
        rows = {r["claim_id"]: r for r in pipeline.open_claim_rows(self.conn)}
        for c in self.open:
            r, p = rows[c["claim_id"]], self.payer[c["payer_id"]]
            if c["status"] in ("denied", "partially_paid"):
                exp = (c["adjudicated_date"] - AS_OF).days + p["appeal_window_days"]
                self.assertEqual(r["deadline_type"], "appeal")
                self.assertEqual(int(r["days_to_deadline"]), exp)
            elif c["status"] == "no_response":
                exp = (c["date_of_service"] - AS_OF).days + p["timely_filing_days"]
                self.assertEqual(r["deadline_type"], "timely_filing")
                self.assertEqual(int(r["days_to_deadline"]), exp)
            else:
                self.assertEqual(r["deadline_type"], "none")
                self.assertIsNone(r["days_to_deadline"])

    # ---- Scores / worklist ----------------------------------------------
    def test_stored_scores_match_python_and_worklist_is_sorted(self):
        rows = pipeline.open_claim_rows(self.conn)
        wl = self.q("worklist")
        self.assertEqual(len(wl), 500)
        self.assertFalse(wl["score"].isna().any())
        self.assertTrue(wl["score"].is_monotonic_decreasing)
        stored = dict(zip(wl["claim_id"], wl["score"]))
        for r in rows[:100]:
            self.assertAlmostEqual(stored[r["claim_id"]], score_claim(r).score, places=1)

    def test_log_followup_snoozes_claim(self):
        wl = self.q("worklist")
        cid, before = int(wl["claim_id"].iloc[0]), float(wl["score"].iloc[0])
        pipeline.log_followup(self.conn, cid, "test call, ref T-1")
        after = float(self.q("worklist").set_index("claim_id").loc[cid, "score"])
        self.assertAlmostEqual(before - after, 10.0, places=1)
        tl = self.q("claim_timeline", {"claim_id": cid})
        self.assertEqual(tl["event_type"].iloc[-1], "followup_call")

    def test_suggestion_cache(self):
        row = pipeline.open_claim_rows(self.conn)[0]
        calls = []

        def complete(system, user):
            calls.append(1)
            return ('{"next_action":"check_claim_status","rationale":"Status check.",'
                    '"call_script":["Hi","Status?","Ref number?"],"have_ready":[],"escalate_if":""}')
        complete.model = "fake"
        first = pipeline.suggestion_for(self.conn, row, score_claim(row), complete)
        second = pipeline.suggestion_for(self.conn, row, score_claim(row), complete)
        self.assertEqual(first["source"], "llm")
        self.assertEqual(len(calls), 1)
        self.assertIn("Served from cache", second["warnings"])


if __name__ == "__main__":
    unittest.main()
