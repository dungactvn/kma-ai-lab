import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from psca_clean import check_clean_v7 as check, v7_eval, v7_trace


class TraceV7(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = dict(dataset_id="demo", documents=[dict(doc_id="d", source="demo", text="red")],
                         questions=[dict(question_id="q", question="red", source_doc_ids=["d"],
                                         reference_answer="red")])
        self.path = self.root / "hotpotqa-trace.json"

    def test_two_reports_in_one_directory(self):
        for name in ("hotpotqa", "multihop_rag"):
            check.run_clean(name, self.data, self.root)
        for name in ("hotpotqa", "multihop_rag"):
            self.assertEqual(v7_trace.verify(self.root / f"{name}-trace.json"), 3)

    def test_modified_raw_output(self):
        check.run_clean("hotpotqa", self.data, self.root)
        (self.root / "hotpotqa-ket-qua.jsonl").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "ket-qua"):
            v7_trace.verify(self.path)

    def test_missing_output(self):
        check.run_clean("hotpotqa", self.data, self.root)
        (self.root / "hotpotqa-clean.json").unlink()
        with self.assertRaisesRegex(ValueError, "clean.json"):
            v7_trace.verify(self.path)

    def test_omitted_hash(self):
        check.run_clean("hotpotqa", self.data, self.root)
        info = json.loads(self.path.read_text(encoding="utf-8"))
        info["sha256"].pop("hotpotqa-clean.json")
        check.save(self.path, info)
        with self.assertRaisesRegex(ValueError, "file list"):
            v7_trace.verify(self.path)

    def test_generated_answer_metadata(self):
        with patch.object(v7_eval, "installed_models", return_value={"demo": "digest"}), \
                patch.object(v7_eval.pilot, "generate_answer", return_value="red"):
            view = v7_eval.evaluate("hotpotqa", self.data, self.root, "bm25", "demo",
                                    None, lambda msg: None, None)
        self.assertEqual(view["run_config"]["generation_seed"], 42)
        self.assertEqual(v7_trace.verify(self.path), 4)
