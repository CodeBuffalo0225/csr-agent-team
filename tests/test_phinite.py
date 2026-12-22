"""The Phinite tools in phinite/tools: their own checks, and the limits they copy from the engine."""
import json
import subprocess
import sys
import unittest

from helpers import ROOT
from csrdesk import thresholds

PH = ROOT / "phinite"
sys.path.insert(0, str(PH / "tools"))
import ams_intake  # noqa: E402
import csr_router  # noqa: E402
import underwriting  # noqa: E402

JEV = {"differs": {"choice": "differs", "confidence": 1.0}, "matches": {"choice": "matches", "confidence": 0.88}}


class PhiniteTools(unittest.TestCase):
    def test_check_scripts_pass(self):
        for script in sorted((PH / "checks").glob("check_*.py")):
            with self.subTest(script.name):
                r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr[-1500:])

    def test_copied_limits_match_the_engine(self):
        # A Phinite tool is one self-contained file, so it carries copies. They must not drift.
        self.assertEqual(underwriting.AM_BEST, thresholds.AM_BEST_ORDER)
        self.assertEqual(underwriting.AM_BEST_FLOOR, thresholds.AM_BEST_FLOOR)
        self.assertEqual(underwriting.APPETITE_MAX_AGE_DAYS, thresholds.APPETITE_MAX_AGE_DAYS)
        self.assertEqual(underwriting.RULES["largest_loss_usd"], thresholds.LARGE_LOSS_USD)
        self.assertEqual(underwriting.LARGEST_LOSS_USD_BY_LINE, thresholds.LARGE_LOSS_USD_BY_LINE)
        self.assertEqual(csr_router.URGENT_LOSS_USD, thresholds.CLAIM_URGENT_USD)
        self.assertEqual(csr_router.MAX_REVISIONS_PER_SPECIALIST, thresholds.MAX_AE_REVISIONS_PER_CSR)

    def test_samples_reach_the_documented_result(self):
        want = {"hawksoft-class-mismatch": ("differs", "U-9", None), "hawksoft-class-corrected": ("differs", "U-3", "WHOLESALE"),
                "epic-clean": ("matches", "U-1", "RETAIL"), "ams360-clean": ("matches", "U-1", "RETAIL")}
        day = underwriting._today
        underwriting._today = lambda: __import__("datetime").date(2026, 12, 22)
        self.addCleanup(setattr, underwriting, "_today", day)
        for name, (jev, rule, route) in want.items():
            with self.subTest(name):
                p = json.loads((PH / "samples" / f"uw-{name}.json").read_text(encoding="utf-8"))
                facts = ams_intake.main(p, {})["output"]
                r = underwriting.main({**p, **facts, "ops_check": JEV[jev]}, {})["output"]
                self.assertEqual((r["rule"], r["suggested_route"], r["nothing_submitted"]), (rule, route, True))


if __name__ == "__main__":
    unittest.main()
