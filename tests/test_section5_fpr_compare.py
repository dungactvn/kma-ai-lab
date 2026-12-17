import importlib.util
import tempfile
import unittest
from pathlib import Path

script = Path(__file__).resolve().parents[1] / "experiments/section5_validation/compare_fpr.py"
spec = importlib.util.spec_from_file_location("compare_fpr", script)
fpr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fpr)


class TestFprCompare(unittest.TestCase):
    def test_threshold_and_direction(self):
        ids = sorted(map(str, range(5000)), key=fpr.digest)
        scores = {key: i % 2500 + 1 for i, key in enumerate(ids)}
        second = scores.copy()
        second[ids[-1]] = 1
        second[ids[2500]] = 2500
        for pct, count in [(1, 25), (5, 125)]:
            r = fpr.compare(scores, second, pct)
            self.assertEqual(r["thresholds"], (2500-count,)*2)
            self.assertEqual(r["counts"], (count, count))
            self.assertEqual(r["added"], [fpr.digest(ids[2500])])
            self.assertEqual(r["removed"], [fpr.digest(ids[-1])])

    def test_ties(self):
        scores = dict.fromkeys(map(str, range(5000)), 1)
        self.assertEqual(fpr.compare(scores, scores, 5)["counts"], (0, 0))

    def test_mismatch(self):
        with self.assertRaises(ValueError):
            fpr.compare({"a": 1}, {"b": 1}, 5)

    def test_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "scores.csv"
            for data in ["a,1\na,1", "a,nan", "a,inf", ",3", "a,1"]:
                file.write_text("doc_id,ppl\n" + data, encoding="utf-8")
                with self.assertRaises(ValueError):
                    fpr.read_scores(file)

    def test_native_and_legacy(self):
        import math
        ids = sorted(map(str, range(5000)), key=fpr.digest)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scores.csv"
            legacy = ["doc_id,ppl"]
            native = ["split,doc_id,max_nll,max_perplexity"]
            for i, key in enumerate(ids):
                split = "calibration" if i < 2500 else "evaluation"
                value = i % 2500 + 1
                legacy.append(f"{key},{value}")
                native.append(f"{split},{key},{math.log(value)},{value}")
            path.write_text(chr(10).join(legacy), encoding="utf-8")
            expected = fpr.read_scores(path)
            text = chr(10).join(native)
            path.write_text(text, encoding="utf-8-sig")
            self.assertEqual(fpr.read_scores(path), expected)
            self.assertEqual([r["evaluation_fp"] for r in fpr.recount(expected)], [25, 125])
            path.write_text(text.replace("calibration,", "evaluation,", 1), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "split"):
                fpr.read_scores(path)

    def test_bad_nll(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scores.csv"
            path.write_text("split,doc_id,max_nll,max_perplexity\ncalibration,a,1,1", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "NLL"):
                fpr.read_scores(path)
