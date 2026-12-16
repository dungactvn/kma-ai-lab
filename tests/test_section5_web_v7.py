"""Regression checks for clean v7 web runs, with no external data or API calls."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import psca_clean_web as web
    from psca_clean import check_clean_v7 as v7
finally:
    sys.path.pop(0)


def config(name="hotpotqa-v7"):
    return dict(dataset=name, model="mistral", mode="bm25", use_lcc=False)


class WebV7(unittest.TestCase):
    def test_v7_requires_operator_directory(self):
        self.assertEqual(web.start(config())[0], 400)

    def test_no_custom_paths_or_other_modes(self):
        for change in ({"mode": "hybrid"}, {"mode": "local"}, {"path": "user.json"},
                       {"dataset": "../test"}, {"use_lcc": True}, {"source_guard": True}):
            with self.subTest(change=change):
                self.assertEqual(web.start(config() | change, v7_dir=Path("."))[0], 400)

    def test_single_job(self):
        with patch.object(web, "CURRENT", {"state": "running"}):
            self.assertEqual(web.start(config("multihop-v7"), v7_dir=Path("."))[0], 409)

    def test_modified_release_no_output(self):
        with TemporaryDirectory() as d, patch.object(web, "CURRENT", {}):
            folder = Path(d)
            (folder / v7.RELEASES["hotpotqa"][0]).write_bytes(b"{}")
            with patch.object(web, "RUNS", folder / "runs"):
                web.v7_worker("job", ("hotpotqa", folder))
                self.assertEqual(web.status()["state"], "error")
                self.assertIn("SHA-256", web.status()["message"])
                self.assertFalse(web.RUNS.exists())

    def test_rank_reused_without_query_leakage(self):
        docs = [{"doc_id": "b", "text": "cat"}, {"doc_id": "a", "text": "cat"},
                {"doc_id": "c", "text": "dog"}]
        rank = v7.pilot.bm25_retriever(docs)
        self.assertEqual(rank("cat", 1), ["a"])
        self.assertEqual(rank("dog"), ["c"])
        self.assertEqual(rank("fish"), [])
        self.assertEqual(rank("CAT"), ["a", "b"])

    def test_report_persisted(self):
        sample = {
            "dataset_version": v7.RELEASES["multihop_rag"][1],
            "corpus": [{"doc_id": "x", "text": "example",
                        "provenance": {"source_name": "demo", "source_id": "X"}}],
            "clean_queries": [{"query_id": "q1", "question": "example",
                               "ground_truth_answer": "example", "supporting_doc_ids": ["x"]}],
        }
        with TemporaryDirectory() as d, patch.object(web, "CURRENT", {}), \
                patch.object(web, "RUNS", Path(d)), patch.object(v7, "read_release", return_value=sample):
            web.v7_worker("job", ("multihop_rag", Path(d)))
            state = web.status()
            self.assertEqual(state["state"], "done")
            saved = web.RUNS / "job" / "multihop_rag-bao-cao.json"
            self.assertEqual(state["report"], json.loads(saved.read_text(encoding="utf-8")))
            self.assertEqual(state["report"]["run_config"]["top_k"], 5)
