import json
import unittest

from tests._helpers import make_row
from ar_demo import llm
from ar_demo.scoring import score_claim


def good_payload(**over):
    obj = {
        "next_action": "submit_corrected_claim",
        "rationale": "Denied CO-16 for missing information; quick fix.",
        "call_script": ["Hi, calling about claim SYN-2026-000001.",
                        "It denied CO-16. Which field is missing?",
                        "Can I get a reference number?"],
        "have_ready": ["Claim copy"],
        "escalate_if": "Rep can't identify the missing field.",
    }
    obj.update(over)
    return obj


def fake(text_or_exc):
    def complete(system, user):
        if isinstance(text_or_exc, Exception):
            raise text_or_exc
        return text_or_exc
    complete.model = "fake-model"
    return complete


class LLMTests(unittest.TestCase):
    def setUp(self):
        self.row = make_row()
        self.score = score_claim(self.row)

    def test_valid_llm_output_is_used(self):
        s = llm.suggest(self.row, self.score, fake(json.dumps(good_payload())))
        self.assertEqual(s.source, "llm")
        self.assertEqual(s.model, "fake-model")
        self.assertEqual(s.next_action, "submit_corrected_claim")
        self.assertEqual(s.warnings, [])

    def test_code_fenced_json_is_parsed(self):
        text = "```json\n" + json.dumps(good_payload()) + "\n```"
        self.assertEqual(llm.suggest(self.row, self.score, fake(text)).source, "llm")

    def test_unknown_action_falls_back(self):
        s = llm.suggest(self.row, self.score,
                        fake(json.dumps(good_payload(next_action="threaten_payer"))))
        self.assertEqual(s.source, "rules_fallback")
        self.assertIn("not in allowed list", s.warnings[0])

    def test_hallucinated_amount_falls_back(self):
        bad = good_payload(call_script=["Hi.", "You owe us $9,999.00.", "Thanks."])
        s = llm.suggest(self.row, self.score, fake(json.dumps(bad)))
        self.assertEqual(s.source, "rules_fallback")
        self.assertIn("9,999.00", s.warnings[0])

    def test_known_amount_is_allowed(self):
        ok = good_payload(call_script=["Hi.", "Balance is $1,000.00.", "Thanks."])
        self.assertEqual(llm.suggest(self.row, self.score, fake(json.dumps(ok))).source, "llm")

    def test_garbage_and_errors_fall_back(self):
        for c in (fake("I think you should call them"), fake(TimeoutError("slow"))):
            s = llm.suggest(self.row, self.score, c)
            self.assertEqual(s.source, "rules_fallback")
            self.assertTrue(s.warnings)

    def test_bad_script_shape_rejected(self):
        problems = llm.validate(good_payload(call_script="call them"), self.row)
        self.assertTrue(any("call_script" in p for p in problems))

    def test_no_llm_uses_rules(self):
        s = llm.suggest(self.row, self.score, None)
        self.assertEqual(s.source, "rules_fallback")
        self.assertGreaterEqual(len(s.call_script), 5)

    def test_prompt_is_minimum_necessary(self):
        system, user = llm.build_prompt(self.row, self.score)
        payload = json.loads(user)
        self.assertNotIn("member_id", payload["claim"])
        self.assertNotIn("SYNM-", user)
        self.assertNotIn("patient_id", user)
        for action in llm.ALLOWED_ACTIONS:
            self.assertIn(action, system)

    def test_member_id_filled_locally(self):
        out = llm.render_script(["member ID [member ID] please"], self.row)
        self.assertEqual(out, ["member ID SYNM-ABCDEF12 please"])

    def test_rules_actions(self):
        cases = [
            (dict(status="denied", denial_code="CO-197"), "request_retro_authorization"),
            (dict(status="denied", denial_code="CO-50"), "file_appeal"),
            (dict(status="denied", denial_code="CO-27"), "verify_eligibility_and_rebill"),
            (dict(status="denied", denial_code="CO-16", days_to_deadline=-3), "write_off_review"),
            (dict(status="partially_paid"), "dispute_underpayment"),
            (dict(status="appealed"), "check_appeal_status"),
            (dict(status="no_response", days_since_submit=45), "resubmit_claim"),
            (dict(status="no_response", days_since_submit=10), "check_claim_status"),
            (dict(status="pending"), "check_claim_status"),
        ]
        for over, expected in cases:
            self.assertEqual(llm.rules_action(make_row(**over)), expected, over)
            self.assertIn(expected, llm.ALLOWED_ACTIONS)

    def test_every_rules_suggestion_renders(self):
        for code in llm.DENIAL_CODE_ACTION:
            s = llm.rules_suggestion(make_row(denial_code=code))
            self.assertIn(s.next_action, llm.ALLOWED_ACTIONS)

    def test_cache_key_stable(self):
        a = llm.cache_key("s", "u", "m")
        self.assertEqual(a, llm.cache_key("s", "u", "m"))
        self.assertNotEqual(a, llm.cache_key("s", "u2", "m"))


if __name__ == "__main__":
    unittest.main()
