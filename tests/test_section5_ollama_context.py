import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from psca_clean import pilot, v7_eval


class ContextTest(unittest.TestCase):
    def test_setting(self):
        with patch.dict(os.environ, {"KMAI_CLEAN_NUM_CTX": "8192"}):
            self.assertEqual(pilot.clean_generation_context(), 8192)
            for bad in ("", "abc", "0", "-1"):
                os.environ["KMAI_CLEAN_NUM_CTX"] = bad
                with self.assertRaises(ValueError):
                    pilot.clean_generation_context()

    def test_legacy_call(self):
        with patch.object(pilot, "ollama_request", return_value={"message": {"content": "x"}}) as api:
            self.assertEqual(pilot.generate_answer("test", "q", "context"), "x")
            self.assertNotIn("num_ctx", api.call_args.args[1]["options"])

    def run_flat(self, folder, cloud=None):
        data = dict(dataset_id="d", documents=[dict(doc_id="a", text="hello")],
                    questions=[dict(question_id="q", question="?", source_doc_ids=["a"])])
        raw = Path(folder) / "test.jsonl"
        with patch.object(pilot, "bm25_retriever", create=True, return_value=lambda q: ["a"]):
            v7_eval.flat(data, "bm25", "test", {}, Path(folder), raw, lambda msg: None,
                         cloud, num_ctx=8192)
        return json.loads(raw.read_text(encoding="utf-8"))

    def test_ollama(self):
        response = dict(message=dict(content="ok"), prompt_eval_count=15, eval_count=2, done_reason="stop")
        with TemporaryDirectory() as folder, patch.object(pilot, "ollama_request", return_value=response) as api:
            row = self.run_flat(folder)
            self.assertEqual(api.call_args.args[1]["options"], dict(seed=42, temperature=0, num_ctx=8192))
            self.assertEqual(row["ollama_generation"], dict(num_ctx=8192, prompt_eval_count=15,
                                                           eval_count=2, done_reason="stop"))

    def test_cloud(self):
        cloud = Mock(models={"provider": "test"})
        cloud.answer.return_value = "ok"
        with TemporaryDirectory() as folder, patch.object(pilot, "ollama_request") as api:
            row = self.run_flat(folder, cloud)
            self.assertEqual(row["status"], "ok")
            self.assertNotIn("ollama_generation", row)
            api.assert_not_called()
