"""Check clean v7 opt-in and provider routing without real credentials or requests."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import psca_clean_web as web
from psca_clean import v7_eval as ev
from model_providers import OllamaError


class CloudV7(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(dataset="multihop-v7", mode="bm25", use_lcc=False, model="gemini",
                        judge="groq", generate=True, build=False, cloud_confirmed=True)
        self.data = dict(dataset_id="demo", documents=[dict(doc_id="d", source="demo", text="red")],
                         questions=[dict(question_id=q, question="red", source_doc_ids=["d"],
                                         reference_answer="private_ref") for q in ("a", "b")])
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.keys = self.enterContext(patch("model_providers.read_local_keys", return_value={
            "GEMINI_API_KEY":"test-gemini-key", "GROQ_API_KEY":"test-groq-key"}))
        self.request = self.enterContext(patch("model_providers.ModelProviders.request"))

    def evaluate(self, chat="gemini", judge="groq"):
        return ev.evaluate("multihop_rag", self.data, self.root, "bm25",
                           chat, judge, lambda x: None, None)

    def test_reject_unconfirmed_or_inapplicable(self):
        for update in ({"cloud_confirmed":False}, {"cloud_confirmed":1}, {"mode":"local"},
                       {"generate":False, "judge":""}, {"model":"invalid"}, {"endpoint":"x"}):
            self.assertEqual(web.start(self.cfg | update, v7_dir=self.root)[0], 400)
        local = self.cfg | dict(mode="local", model="mistral")
        self.assertEqual(web.plan_v7(local, self.root)[5], "groq")
        self.request.assert_not_called()

    def test_generation_and_judge_are_separate(self):
        self.request.side_effect = [("A",False), ("B",False), ('{"yes":true}',False), ('{"yes":false}',False)]
        with patch.object(ev, "installed_models", side_effect=AssertionError):
            view = self.evaluate()
        cfg = view["run_config"]
        self.assertEqual(cfg["cloud_calls"], {"generate":2, "judge":2})
        self.assertEqual([c.args[0] for c in self.request.call_args_list], ["gemini"]*2 + ["groq"]*2)
        self.assertNotIn("private_ref", str(self.request.call_args_list[0].args[-1]))
        self.assertIn("private_ref", str(self.request.call_args_list[-1].args[-1]))
        self.assertNotIn("test-gemini-key", json.dumps(view))
        self.assertNotIn("test-groq-key", json.dumps(view))
        self.assertEqual(view["summary"]["flat_bm25_retrieval"]["correct"], 1)

    def test_quota_stops_further_requests(self):
        self.request.side_effect = OllamaError("HTTP 429")
        view = self.evaluate()
        self.assertEqual(self.request.call_count, 1)
        self.assertEqual(view["cloud_error"], "HTTP 429")
        self.assertEqual(view["summary"]["flat_bm25_retrieval"]["graded"], 0)

    def test_missing_key_stops_before_generation(self):
        self.keys.return_value = {"GEMINI_API_KEY":"test-key"}
        with self.assertRaisesRegex(ValueError, "groq"):
            self.evaluate()
        self.request.assert_not_called()

    def test_local_retrieval_never_loads_cloud_keys(self):
        self.evaluate(None, None)
        self.keys.assert_not_called()
        self.request.assert_not_called()

    def test_bad_and_truncated_verdict_remain_ungraded(self):
        self.request.side_effect = [("A",False), ("B",False), ('{"yes":1}',False), ('{"yes":true}',True)]
        view = self.evaluate("groq", "gemini")
        self.assertEqual(view["judge_errors"], 2)
        self.assertEqual(view["summary"]["flat_bm25_retrieval"]["graded"], 0)

    def test_generator_failure_does_not_block_other_judge(self):
        self.request.side_effect = [("A", False), OllamaError("Gemini trả HTTP 503."),
                                    ('{"yes":true}', False)]
        view = self.evaluate()
        self.assertEqual(view["run_config"]["cloud_calls"], {"generate":2, "judge":1})
        self.assertEqual(view["judge_errors"], 0)
        self.assertEqual(view["summary"]["flat_bm25_retrieval"]["graded"], 1)

    def test_retry_limit_and_recovery(self):
        from psca_clean.v7_cloud import Cloud, CloudStop
        c = Cloud({"gemini"}, retry_503=True)
        error = OllamaError("Gemini trả HTTP 503.")
        self.request.side_effect = [error, ("ok", False), error, error]
        with patch("psca_clean.v7_cloud.time.sleep") as wait:
            self.assertEqual(c.call(c.models["gemini"], "s", "u"), "ok")
            for _ in range(2):
                with self.assertRaises(CloudStop):
                    c.call(c.models["gemini"], "s", "u")
            self.assertEqual([x.args[0] for x in wait.call_args_list], [5, 15])
            self.assertEqual(c.calls["generate"], 4)

    def test_resume_keeps_answer_and_grade(self):
        from psca_clean.resume_v7 import resume
        self.data["documents"] += [dict(doc_id=str(i), source="demo", text="red") for i in range(4)]
        self.request.side_effect = [("first", False), OllamaError("Gemini trả HTTP 503."),
                                    ('{"yes":false}', False)]
        view = self.evaluate()
        view["run_config"]["mode"] = "hybrid"
        for r in view["rows"]:
            r["system"] = ev.SYSTEM["hybrid"]
            r["retrieved_doc_ids"] = ["d","0","1","2","3"]
        src = self.root / "source.json"
        ev.v7.save(src, view)
        with patch.object(ev.v7, "read_release"), patch.object(ev.v7, "clean_split", return_value=self.data):
            self.request.reset_mock()
            resume(src, self.root)
            self.request.assert_not_called()
            self.request.side_effect = [("second", False), ('{"yes":true}', False)]
            target = resume(src, self.root, confirm=True, root=self.root)
            self.assertEqual(ev.v7_trace.verify(target.parent / "multihop_rag-trace.json"), 3)
            out = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(out["rows"][0]["answer_or_cli_output"], "first")
            self.assertEqual([r["correct"] for r in out["rows"]], [0, 1])
            resume(target, self.root, confirm=True, root=self.root)
            self.assertEqual(self.request.call_count, 2)
            view["rows"][0]["question"] = "changed"
            ev.v7.save(src, view)
            with self.assertRaises(ValueError):
                resume(src, self.root, confirm=True, root=self.root)
            self.assertEqual(self.request.call_count, 2)
