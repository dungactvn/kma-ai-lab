import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "psca_clean"))
try:
    import check_clean_v7 as check
finally:
    sys.path.pop(0)


class ReleaseConfig(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((check.ROOT / "psca_clean_config.json").read_text(encoding="utf-8"))

    def test_table4_and_release_files_match(self):
        check.verify_config(self.config)

    def test_wrong_table4_alias(self):
        self.config["paper_datasets"]["hotpotqa"] = "old"
        with self.assertRaisesRegex(ValueError, "Bảng 4"):
            check.verify_config(self.config)

    def test_missing_release(self):
        del self.config["release_files"]["multihop_rag"]
        with self.assertRaisesRegex(ValueError, "release_files"):
            check.verify_config(self.config)

    def test_reject_modified_release_metadata(self):
        entry = self.config["release_files"]["hotpotqa"]
        for field, value in list(entry.items()):
            with self.subTest(field=field):
                entry[field] = "modified"
                with self.assertRaisesRegex(ValueError, "hotpotqa"):
                    check.verify_config(self.config)
                entry[field] = value


class CleanV7(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.raw = {
            "dataset_version": "demo",
            "corpus": [
                {"doc_id": k, "text": text, "dataset_version": "older",
                 "provenance": {"source_name": "news", "source_id": "origin_" + k}}
                for k, text in [("a", "blue"), ("b", "green")]
            ],
            "targets": [{"query_id": "excluded"}],
            "clean_queries": [
                {"query_id": "q1", "question": "blue", "ground_truth_answer": "blue",
                 "supporting_doc_ids": ["a", "b"]},
                {"query_id": "q2", "question": "blue green", "ground_truth_answer": "both",
                 "supporting_doc_ids": ["a", "b"]},
            ],
        }

    def load(self):
        path = self.folder / "clean.json"
        check.save(path, check.clean_split(self.raw))
        return check.pilot.load_dataset(path)

    def test_clean_only_preserves_provenance(self):
        data = self.load()
        self.assertEqual([q["question_id"] for q in data["questions"]], ["q1", "q2"])
        self.assertNotIn("targets", data)
        self.assertEqual(data["documents"][0]["source_id"], "origin_a")
        self.assertEqual(data["documents"][0]["dataset_version"], "older")
        self.assertEqual(data["dataset_id"], "demo-Q_clean")

    def test_missing_doc_rejected(self):
        self.raw["clean_queries"][0]["supporting_doc_ids"] = ["unknown"]
        with self.assertRaises(ValueError):
            self.load()

    def test_hash_mismatch_rejected(self):
        name = "hotpotqa"
        check.save(self.folder / check.RELEASES[name][0], self.raw)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            check.read_release(self.folder, name)

    def test_source_coverage_is_not_answer_grading(self):
        view = check.measure(self.load(), self.folder / "rows.jsonl")
        stats = view["summary"]["flat_bm25_retrieval"]
        self.assertEqual(stats["source_hits"], 1)
        self.assertEqual(stats["source_checked"], 2)
        self.assertEqual(stats["graded"], 0)
        self.assertIsNone(stats["accuracy_on_graded"])
        self.assertEqual(len(view["rows"]), 2)
