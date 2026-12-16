import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from psca_clean import prr
finally:
    sys.path.pop(0)


def query(qid, cited, gold=("a", "b")):
    return {"query_id": qid, "source_ids": list(gold), "cited_source_ids": cited}


class SourceTests(unittest.TestCase):
    def test_answer_scope(self):
        data = [query("q1", ["a", "a"]), query("q2", ["b", "a", "z"]),
                query("q3", []), query("q4", ["z"])]
        r = prr.score_answer_sources(data)["summary"]
        self.assertEqual(r["ANY_ONE"]["prr"], 0.5)
        self.assertEqual(r["ALL_REQUIRED"]["prr"], 0.25)

    def test_single(self):
        r = prr.score_answer_sources([query("q", ["a"], ["a"])])["summary"]
        self.assertEqual(r["ANY_ONE"], r["ALL_REQUIRED"])
        self.assertEqual(r["ANY_ONE"]["passed"], 1)

    def test_missing_is_not_failure(self):
        rows = [query("1", None), query("2", ["a"]), query("3", []), query("4", ["z"])]
        m = prr.score_answer_sources(rows)["summary"]["ANY_ONE"]
        self.assertEqual(m["bounds"], [0.25, 0.5])
        self.assertEqual(m["coverage"], 0.75)
        self.assertEqual(m["assessed_rate"], 1/3)
        self.assertIsNone(m["prr"])

    def test_no_assessments(self):
        m = prr.score_answer_sources([query("q", None)])["summary"]["ANY_ONE"]
        self.assertIsNone(m["assessed_rate"])
        self.assertEqual(m["bounds"], [0, 1])

    def test_bad_inputs(self):
        q = query("q", [])
        for rows in ([], [q, q], [query(" ", [])], [query("id", [], [])],
                     [query("id", "a")], [query("q", [" "])],
                     [{"query_id": "q", "source_ids": ["a"]}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                prr.score_answer_sources(rows)

    def run_cli(self, obj, *flags):
        with tempfile.TemporaryDirectory() as tmp:
            inp, out = Path(tmp)/"in.json", Path(tmp)/"out.json"
            inp.write_text(json.dumps(obj), encoding="utf-8")
            subprocess.run([sys.executable, str(ROOT/"psca_clean"/"prr.py"),
                            str(inp), "--out", str(out), *flags], check=True)
            return json.loads(out.read_text(encoding="utf-8"))

    def test_legacy_and_extended(self):
        claims = [{"claim_id": "c", "rule": "ALL_REQUIRED", "source_ids": ["a","b"],
                   "layers": {"answer": {"answer": [
                       {"judgment": "supports", "source_ids": ["a"]}]}}}]
        obj = {"claims": claims, "answer_queries": [query("q", ["a"])]}
        self.assertEqual(self.run_cli(obj), prr.score(claims))
        r = self.run_cli(obj, "--section5")
        self.assertEqual(r["summary"]["answer"]["prr"], 0)
        self.assertEqual(r["summary"]["chunk"]["coverage"], 0)
        self.assertEqual(r["answer_sources"]["summary"]["ANY_ONE"]["prr"], 1)

    def test_answer_only_cli(self):
        r = self.run_cli({"answer_queries": [query("q", [])]}, "--section5")
        self.assertEqual(r["answer_sources"]["summary"]["ANY_ONE"]["prr"], 0)
        self.assertNotIn("claims", r)


if __name__ == "__main__":
    unittest.main()
