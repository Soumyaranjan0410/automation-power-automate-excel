"""Run with:  python -m unittest discover -s tests -v"""
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from recon import generate_data
from recon.config import DEFAULT
from recon.matching import build_exceptions, match, normalize_name, normalize_ref
from recon.reporting import build_summary, evaluate, write_outputs


def _ledger(rows):
    return pd.DataFrame(rows, columns=["ledger_id", "posting_date", "amount", "reference",
                                       "counterparty", "gl_account", "description"])


def _bank(rows):
    return pd.DataFrame(rows, columns=["bank_txn_id", "value_date", "amount", "bank_reference",
                                       "payer_payee", "narrative"])


class TestNormalisation(unittest.TestCase):
    def test_reference_formats_normalise_to_same_value(self):
        self.assertEqual(normalize_ref("INV-10234"), "INV10234")
        self.assertEqual(normalize_ref("inv 10234 "), "INV10234")
        self.assertEqual(normalize_ref(float("nan")), "")

    def test_company_suffixes_removed(self):
        self.assertEqual(normalize_name("Northwind Traders Ltd"), "NORTHWIND TRADERS")


class TestMatchingRules(unittest.TestCase):
    def setUp(self):
        self.ledger = _ledger([
            ["GL-1", "2026-10-01", 1500.00, "INV-11111", "Contoso Retail Group", "AR", "x"],
            ["GL-2", "2026-10-02", -820.40, "PO-22222", "Lucerne Publishing", "AP", "x"],
            ["GL-3", "2026-10-05", 990.00, "INV-33333", "Coho Winery", "AR", "x"],
            ["GL-4", "2026-10-06", 4200.00, "INV-44444", "Alpine Ski House", "AR", "x"],
        ])
        self.bank = _bank([
            ["BK-1", "2026-10-02", 1500.00, "INV11111", "CONTOSO RETAIL GRO", "ACH CREDIT"],   # exact
            ["BK-2", "2026-10-03", -820.40, "PO-22232", "LUCERNE PUBLISHING", "ACH DEBIT"],    # typo -> fuzzy
            ["BK-3", "2026-10-06", 975.00, "INV 33333", "COHO WINERY", "ACH CREDIT"],          # fee deducted
            ["BK-4", "2026-10-07", -35.00, "", "BANK CHARGES", "SERVICE FEE"],                 # bank only
            ["BK-5", "2026-10-02", 1500.00, "INV11111", "CONTOSO RETAIL GRO", "ACH CREDIT"],   # duplicate
        ])
        self.matched, un_l, un_b, bank_prep = match(self.ledger, self.bank, DEFAULT)
        self.exc = build_exceptions(self.matched, un_l, un_b, bank_prep, "2026-10-31", DEFAULT)
        self.pairs = dict(zip(self.matched["bank_txn_id"], self.matched["ledger_id"]))

    def test_exact_and_fuzzy_matches(self):
        self.assertEqual(self.pairs.get("BK-1"), "GL-1")
        self.assertEqual(self.pairs.get("BK-2"), "GL-2")
        self.assertEqual(self.pairs.get("BK-3"), "GL-3")
        types = dict(zip(self.matched["bank_txn_id"], self.matched["match_type"]))
        self.assertEqual(types["BK-1"], "exact")
        self.assertEqual(types["BK-2"], "fuzzy")

    def test_exceptions_are_classified(self):
        by_id = dict(zip(self.exc["transaction_id"], self.exc["exception_type"]))
        self.assertEqual(by_id["BK-4"], "UNMATCHED_BANK")
        self.assertEqual(by_id["BK-5"], "POSSIBLE_DUPLICATE")
        self.assertEqual(by_id["GL-4"], "UNMATCHED_LEDGER")
        self.assertEqual(by_id["BK-3"], "AMOUNT_VARIANCE")
        self.assertTrue(self.exc["exception_id"].is_unique)

    def test_difference_fully_explained(self):
        s = build_summary(self.ledger, self.bank, self.matched, self.exc, "2026-10", 0.0)
        self.assertEqual(s["unexplained_difference"], 0.0)


class TestEndToEnd(unittest.TestCase):
    def test_generator_is_reproducible(self):
        a = generate_data.generate(DEFAULT)
        b = generate_data.generate(DEFAULT)
        for x, y in zip(a, b):
            pd.testing.assert_frame_equal(x, y)

    def test_pipeline_on_synthetic_month(self):
        ledger, bank, truth = generate_data.generate(DEFAULT)
        matched, un_l, un_b, bank_prep = match(ledger, bank, DEFAULT)
        exc = build_exceptions(matched, un_l, un_b, bank_prep, "2026-10-31", DEFAULT)
        summary = build_summary(ledger, bank, matched, exc, DEFAULT.period, DEFAULT.opening_balance)
        ev = evaluate(matched, exc, truth)

        self.assertEqual(summary["unexplained_difference"], 0.0)
        self.assertGreaterEqual(ev["precision_pct"], 98.0)
        self.assertGreaterEqual(ev["recall_pct"], 98.0)
        # every bank and ledger line is either matched or an exception, never both / neither
        self.assertEqual(len(matched) + len(un_b), len(bank))
        self.assertEqual(len(matched) + len(un_l), len(ledger))

        with tempfile.TemporaryDirectory() as tmp:
            paths = write_outputs(Path(tmp), matched, exc, summary, ev)
            for p in paths.values():
                self.assertTrue(p.exists() and p.stat().st_size > 0, p)
            payload = json.loads(paths["summary_json"].read_text(encoding="utf-8"))
            self.assertIn("exceptions_by_severity", payload)
            self.assertIn("synthetic data", paths["email_html"].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
