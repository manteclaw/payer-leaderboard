"""Offline tests for payer_leaderboard. Run from the repo root:

    python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import payer_leaderboard as pl  # noqa: E402

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def write_inputs(tmp, rows, labels):
    ledger = Path(tmp) / "ledger.jsonl"
    ledger.write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n")
    labels_path = None
    if labels is not None:
        labels_path = Path(tmp) / "labels.json"
        labels_path.write_text(json.dumps(labels))
    return str(ledger), (str(labels_path) if labels_path
                         else None)


def row(payer, value=10000, rail="base", currency="USDC",
        ts="2026-01-01T00:00:00Z", tx="tx-1"):
    return {"rail": rail, "from": payer, "value": value,
            "currency": currency, "ts": ts, "tx": tx}


class SampleDataTests(unittest.TestCase):
    """The shipped synthetic sample must demonstrate every rule."""

    @classmethod
    def setUpClass(cls):
        cls.snap = pl.build(
            [str(EXAMPLES / "sample-ledger.jsonl")],
            str(EXAMPLES / "sample-labels.json"))

    def test_prober_excluded_and_labelled(self):
        ranked = [r["payer_truncated"]
                  for r in self.snap["rows"]]
        self.assertNotIn("prober_bot", ranked)
        prober = self.snap["excluded"]["prober"]
        self.assertEqual(prober["label"], "prober")
        self.assertEqual(prober["settlements"], 12)
        self.assertEqual(prober["usd"], 0.12)
        self.assertIn("not demand", prober["note"])
        # The prober has more settlements than any ranked payer:
        # without exclusion it would top the ranking.
        self.assertGreater(
            prober["settlements"],
            max(r["settlements"] for r in self.snap["rows"]))

    def test_self_excluded_from_ranking_and_totals(self):
        ranked = [r["payer_truncated"]
                  for r in self.snap["rows"]]
        self.assertNotIn("self_wallet", ranked)
        self.assertEqual(
            self.snap["excluded"]["self"]["settlements"], 7)
        self.assertEqual(
            self.snap["totals"]["self_excluded_usd"], 0.07)
        # 33 ledger rows - 7 self = 26 in totals/settlements.
        self.assertEqual(self.snap["totals"]["settlements"], 26)
        self.assertEqual(len(self.snap["settlements"]), 26)
        self.assertNotIn(
            "self_wallet",
            [s["payer_truncated"]
             for s in self.snap["settlements"]])

    def test_incentivized_labelled_ranked_not_a_buyer(self):
        task = [r for r in self.snap["rows"]
                if r["payer_truncated"] == "task_runner"]
        self.assertEqual(len(task), 1)
        # task-incentivized in the labels file is normalised.
        self.assertEqual(task[0]["label"], "incentivized")
        self.assertEqual(
            self.snap["totals"]["incentivized_settlements"], 4)
        self.assertEqual(
            self.snap["totals"]["identified_buyers"], 2)

    def test_ranking_order_settlements_then_usd(self):
        order = [(r["rank"], r["payer_truncated"])
                 for r in self.snap["rows"]]
        self.assertEqual(order, [
            (1, "payer_alpha"),   # 5 settlements
            (2, "task_runner"),   # 4
            (3, "payer_beta"),    # 3, $0.06
            (4, "payer_gamma"),   # 2, $0.20 -- count beats USD
        ])

    def test_totals_reconcile(self):
        t = self.snap["totals"]
        self.assertEqual(t["settlements"], 26)
        self.assertEqual(t["usd"], 0.67)
        self.assertEqual(
            t["ranked_settlements"] + t["prober_settlements"],
            t["settlements"])
        self.assertEqual(
            round(t["ranked_usd"] + t["prober_usd"], 2),
            t["usd"])
        self.assertEqual(
            round(sum(s["amount_usd"]
                      for s in self.snap["settlements"]), 2),
            t["usd"])

    def test_unknown_default_and_endpoint_proof(self):
        beta = [r for r in self.snap["rows"]
                if r["payer_truncated"] == "payer_beta"][0]
        self.assertEqual(beta["label"], "unknown")
        proven = [s for s in self.snap["settlements"]
                  if s["endpoint"]]
        self.assertEqual(len(proven), 1)
        self.assertEqual(proven[0]["tx"], "tx-alpha-1")
        self.assertEqual(proven[0]["endpoint"],
                         "example-endpoint")
        # Same payer, same amount, no receipt: not guessed.
        others = [s for s in self.snap["settlements"]
                  if s["payer_truncated"] == "payer_alpha"
                  and s["tx"] != "tx-alpha-1"]
        self.assertTrue(all(s["endpoint"] is None
                            for s in others))

    def test_markdown_rendering(self):
        md = pl.render_markdown(self.snap)
        self.assertIn("| 1 | payer_alpha | base | buyer | 5 |",
                      md)
        self.assertIn("## Excluded from the ranking", md)
        self.assertIn("**prober** — prober_bot", md)
        self.assertIn("**self** — self_wallet", md)
        self.assertIn("not organic demand", md)


class BehaviourTests(unittest.TestCase):
    def test_ranking_tie_breaks_on_usd(self):
        rows = [row("payer_low", 10000, tx="tx-a"),
                row("payer_high", 90000, tx="tx-b")]
        with tempfile.TemporaryDirectory() as tmp:
            ledger, labels = write_inputs(tmp, rows, [])
            snap = pl.build([ledger], labels)
        self.assertEqual(
            [r["payer_truncated"] for r in snap["rows"]],
            ["payer_high", "payer_low"])

    def test_multiple_probers_aggregate(self):
        rows = [row("prober_one", tx="tx-a"),
                row("prober_two", tx="tx-b"),
                row("prober_two", tx="tx-c")]
        labels = [
            {"rail": "base", "address": "prober_one",
             "label": "prober"},
            {"rail": "base", "address": "prober_two",
             "label": "prober"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ledger, labels_path = write_inputs(
                tmp, rows, labels)
            snap = pl.build([ledger], labels_path)
        self.assertEqual(snap["rows"], [])
        self.assertEqual(
            snap["excluded"]["prober"]["settlements"], 3)
        self.assertEqual(snap["excluded"]["prober"]["payers"], 2)
        self.assertEqual(snap["totals"]["settlements"], 3)
        self.assertEqual(snap["totals"]["ranked_settlements"], 0)

    def test_non_usd_uses_labels_total_usd(self):
        rows = [row("payer_ada", 2000000, rail="cardano",
                    currency="ADA", tx="tx-a")]
        labels = [{"rail": "cardano", "address": "payer_ada",
                   "label": "buyer", "total_usd": 0.85}]
        with tempfile.TemporaryDirectory() as tmp:
            ledger, labels_path = write_inputs(
                tmp, rows, labels)
            snap = pl.build([ledger], labels_path)
        self.assertEqual(snap["rows"][0]["usd"], 0.85)
        self.assertEqual(snap["totals"]["usd"], 0.85)
        self.assertIsNone(snap["settlements"][0]["amount_usd"])
        self.assertEqual(snap["settlements"][0]["currency"],
                         "ADA")

    def test_long_payer_id_truncated(self):
        rows = [row("a-very-long-payer-identifier", tx="tx-a")]
        with tempfile.TemporaryDirectory() as tmp:
            ledger, labels = write_inputs(tmp, rows, None)
            snap = pl.build([ledger], labels)
        self.assertEqual(snap["rows"][0]["payer_truncated"],
                         "a-very-lon…")
        self.assertEqual(snap["rows"][0]["label"], "unknown")

    def test_labels_object_form_and_self_alias(self):
        rows = [row("own_wallet", tx="tx-a"),
                row("payer_alpha", tx="tx-b")]
        labels = {"k1": {"rail": "base",
                         "address": "own_wallet",
                         "label": "own-wallet"}}
        with tempfile.TemporaryDirectory() as tmp:
            ledger, labels_path = write_inputs(
                tmp, rows, labels)
            snap = pl.build([ledger], labels_path)
        self.assertEqual(snap["totals"]["settlements"], 1)
        self.assertEqual(
            snap["excluded"]["self"]["settlements"], 1)

    def test_cli_writes_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            rc = pl.main([
                "--ledger",
                str(EXAMPLES / "sample-ledger.jsonl"),
                "--labels",
                str(EXAMPLES / "sample-labels.json"),
                "--format", "json",
                "--output", str(out),
                "--explorer-template",
                "https://example.invalid/tx/{tx}",
            ])
            self.assertEqual(rc, 0)
            snap = json.loads(out.read_text())
        self.assertEqual(snap["totals"]["settlements"], 26)
        self.assertTrue(
            snap["settlements"][0]["tx_url"].startswith(
                "https://example.invalid/tx/"))


if __name__ == "__main__":
    unittest.main()
