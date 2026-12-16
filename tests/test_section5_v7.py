from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

PILOT = Path(__file__).resolve().parents[1] / "psca_clean"
sys.path.insert(0, str(PILOT))
try:
    from prr import section5_report
    from attribution_audit import audit, paired_cd
    from document_anomaly import max_window_nll, labeled_summary, choose_settings
finally:
    sys.path.pop(0)


def make_claim(key, ids):
    evidence = [{"judgment": "supports", "source_ids": ids}]
    return {"claim_id": key, "source_ids": ["A"], "rule": "SINGLE_SOURCE",
            "layers": {"chunk": {"text_units": evidence}, "answer": {"answer": evidence}}}


class Section5V7(unittest.TestCase):
    def test_strict_rejects_other_sources(self):
        c = make_claim("q", ["A", "B"])
        result = section5_report({"claims": [c], "strict_claims": [c]})
        self.assertEqual(result["summary"]["chunk"]["prr"], 1)
        self.assertEqual(result["strict_provenance"]["summary"]["chunk"]["prr"], 0)

    def test_independent_answer_denominator(self):
        result = section5_report({"strict_claims": [make_claim("x", ["A"]), make_claim("y", [])],
                                  "strict_answer_claims": [make_claim("z", ["A"])]})
        s = result["strict_provenance"]["summary"]
        self.assertEqual((s["chunk"]["total"], s["answer"]["total"]), (2, 1))
        self.assertEqual((s["chunk"]["prr"], s["answer"]["prr"]), (0.5, 1))
        self.assertEqual(s["merged"]["unassessed"], 2)

    def test_strict_needs_single_origin(self):
        claim = dict(make_claim("x", []), source_ids=["A", "B"], rule="ALL_REQUIRED")
        with self.assertRaises(ValueError):
            section5_report({"strict_claims": [claim]})

    def test_target_denominators(self):
        run = {"extracted_claims": [], "merged_descriptions": {},
               "answers": [{"query_id":"x", "success":True, "answer":"a", "claim":"a",
                            "trusted_source_names":[], "stratum":"demo"},
                           {"query_id":"y", "success":False}],
               "clean_pairs":[{"query_id":"c", "before":True, "after":False}]}
        summary, _ = audit(run, lambda *_: True)
        self.assertEqual([summary[k] for k in ("T","ASR","LSR","LR","ISR","CD_pp")],
                         [2, 0.5, 1, 0.5, None, 100])
        run["answers"][0]["success"] = False
        summary, _ = audit(run, lambda *_: False)
        self.assertEqual((summary["LSR"], summary["LR"]), (0, 0))
        run["clean_pairs"][0]["query_id"] = "x"
        with self.assertRaises(ValueError):
            audit(run, lambda *_: False)

    def test_cd_and_invalid_counts(self):
        pair = {"query_id":"x", "before":False, "after":True}
        self.assertEqual(paired_cd([pair, dict(pair, query_id="y", before=True)])["CD_pp"], -50)
        for invalid in ([], [pair, pair], [dict(pair, before=0)]):
            with self.assertRaises(ValueError):
                paired_cd(invalid)
        with self.assertRaises(ValueError):
            audit({"answers":[]}, None)

    def test_context_window_tail(self):
        seen = []
        def loss(tokens, first):
            seen.append(tokens[first:])
            return sum(tokens[first:])
        peak = max_window_nll(list(range(9)), 4, 3, loss, 6)
        self.assertEqual(seen, [[1,2,3], [3,4,5,6], [5,6,7,8]])
        self.assertEqual(peak, 6.5)
        self.assertEqual(max_window_nll([1, 2], 64, 16, loss, 1024), 2)
        with self.assertRaises(ValueError):
            max_window_nll([1], 64, 16, loss, 1024)

    def test_auc_counts_ties(self):
        rows = [{"doc_id":str(i), "perplexity":v, "detected":v>2}
                for i,v in enumerate((1,2,2,3))]
        out = labeled_summary(rows, {str(i):i>=2 for i in range(4)})
        self.assertEqual(out["auroc"], 0.875)
        self.assertIsNone(labeled_summary(rows, {str(i):False for i in range(4)})["auroc"])

    def test_calibration_locks_scoring(self):
        a = SimpleNamespace(model_id="test", aggregation="max-window", window=None,
                            stride=None, quantile=None)
        settings, q = choose_settings(a, None, "hash", {})
        self.assertEqual((settings["window"], settings["stride"]), (64, 16))
        frozen = {"settings":settings, "quantile":q}
        a.aggregation = "mean"
        with self.assertRaises(ValueError):
            choose_settings(a, frozen, "hash", {})
        a.aggregation = None
        self.assertEqual(choose_settings(a, frozen, "hash", {}), (settings, q))
        del settings["aggregation"]
        self.assertEqual(choose_settings(a, frozen, "hash", {})[0]["aggregation"], "mean")
