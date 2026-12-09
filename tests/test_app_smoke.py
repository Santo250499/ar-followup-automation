"""Headless smoke test of the Streamlit app using streamlit.testing.AppTest.
Needs streamlit installed and AR_DEMO_TEST_DSN pointing at a loaded test DB."""
import os
import unittest

from tests._helpers import AS_OF, ROOT, have_psycopg, test_dsn

try:
    from streamlit.testing.v1 import AppTest
except ImportError:  # pragma: no cover
    AppTest = None


@unittest.skipUnless(AppTest and test_dsn() and have_psycopg(),
                     "needs streamlit + AR_DEMO_TEST_DSN")
class AppSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ar_demo import db, pipeline
        os.environ["AR_DEMO_DSN"] = test_dsn()
        os.environ.pop("ANTHROPIC_API_KEY", None)        # deterministic: rules fallback
        with db.connect(test_dsn()) as conn:
            pipeline.init_db(conn, seed=42, as_of=AS_OF)

    def test_app_renders_without_errors(self):
        at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=120)
        at.run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("SYNTHETIC DATA ONLY", at.warning[0].value)
        labels = [m.label for m in at.metric]
        for expected in ("Open AR", "Days in AR", "Priority score"):
            self.assertIn(expected, labels)

    def test_suggestion_button(self):
        at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=120)
        at.run()
        at.button(key="suggest_one").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(any("source: rules_fallback" in m.value for m in at.markdown))


if __name__ == "__main__":
    unittest.main()
