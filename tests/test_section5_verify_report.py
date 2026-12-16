import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from psca_clean import report, verify_report_v7 as validator


class ReportCheck(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "rows.jsonl"
        self.data = dict(dataset_id="demo", questions=[dict(question_id="q", question="word",
                         source_doc_ids=["d"], reference_answer="answer")],
                         documents=[dict(doc_id=str(i)) for i in range(6)] + [dict(doc_id="d")])
        self.row = dict(question_id="q", reference_doc_ids=["d"], retrieved_doc_ids=["d"],
                        status="ok", answer="answer", all_reference_docs_retrieved=True)
        self.build()

    def build(self, mode="bm25", grade=None):
        self.row["system"] = validator.SYSTEM[mode]
        key = (self.row["system"], "q")
        raw = {key: self.row}
        qs = {"q": self.data["questions"][0]}
        self.csv = self.path.with_suffix(".csv")
        grades = {} if grade is None else {key: grade}
        report.save_review(self.csv, raw, qs, grades)
        stats = report.summarize(raw, grades, 1)
        self.view = report.build_view_report(self.data, qs, raw, grades, stats, "measured")
        self.view["run_config"] = dict(mode=mode, top_k=None if mode == "local" else 5)

    def check(self):
        self.path.write_text(json.dumps(self.row), encoding="utf-8")
        return validator.check_rows(self.view, self.data, self.path, self.csv)

    def test_ungraded(self):
        self.assertIsNone(self.check()["accuracy_on_graded"])

    def test_summary_changed(self):
        next(iter(self.view["summary"].values()))["source_hits"] = 0
        with self.assertRaisesRegex(ValueError, "tổng hợp"):
            self.check()

    def test_duplicate_question(self):
        self.view["rows"] *= 2
        with self.assertRaisesRegex(ValueError, "trùng"):
            self.check()

    def test_reference_changed(self):
        self.view["rows"][0]["reference_answer"] = "other"
        with self.assertRaisesRegex(ValueError, "reference_answer"):
            self.check()

    def test_csv_conflict(self):
        self.build("hybrid", 1)
        self.assertEqual(self.check()["correct"], 1)
        self.view["rows"][0]["correct"] = 0
        with self.assertRaisesRegex(ValueError, "correct"):
            self.check()

    def test_invalid_ids(self):
        for ids in [["d", "d"], ["d", "unknown"], ["d", "0", "1", "2", "3", "4"]]:
            self.row["retrieved_doc_ids"] = ids
            self.build("dense")
            with self.assertRaises(ValueError):
                self.check()

    def test_partial_graph(self):
        self.row.update(source_mapping="partial", all_reference_docs_retrieved=None)
        self.build("local")
        self.assertEqual(self.check()["source_checked"], 0)
        self.assertIsNone(self.check()["source_hits"])

    def test_graph_has_no_flat_top_k_limit(self):
        self.row.update(source_mapping="complete", retrieved_doc_ids=["d", "0", "1", "2", "3", "4"])
        self.build("local")
        self.assertEqual(self.check()["source_hits"], 1)
