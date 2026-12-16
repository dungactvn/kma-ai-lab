"""Offline tests. No model weights, external releases or graph packages required."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import json

import psca_clean_web as web
from psca_clean import v7_eval as ev, v7_graph as graph


class EvalV7(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = dict(dataset_id="sample", documents=[
            dict(doc_id="A", source="fixture", text="red " * 900),
            dict(doc_id="B", source="fixture", text="blue")],
            questions=[dict(question_id="q1", question="blue", source_doc_ids=["B"], reference_answer="sky"),
                       dict(question_id="q2", question="red", source_doc_ids=["A"], reference_answer="rose")])
        self.seen = []
        self.cfg = dict(dataset="hotpotqa-v7", model="qwen", mode="hybrid",
                        generate=True, judge="mistral", use_lcc=False, build=False)

    def embed(self, model, texts):
        self.seen.extend(texts)
        return [[1., 0.] if "blue" in text else [0., 1.] for text in texts]

    def run_case(self, mode="dense", chat=None, judge=None, callback=None):
        with TemporaryDirectory(dir=self.root) as d, \
                patch.object(ev, "installed_models", lambda keys: {k:"rev" for k in keys}), \
                patch.object(ev.pilot, "get_embeddings", self.embed):
            out = ev.evaluate("hotpotqa", self.data, Path(d), mode, chat, judge, lambda s: None, callback)
            self.assertEqual(out, json.loads((Path(d) / "hotpotqa-bao-cao.json").read_text(encoding="utf-8")))
            self.assertTrue((Path(d) / "phieu-cham.csv").is_file())
            return out

    def test_dense_cache_and_unique_sources(self):
        view = self.run_case()
        self.assertEqual(view["rows"][0]["retrieved_doc_ids"], ["B", "A"])
        self.assertEqual(view["rows"][1]["retrieved_doc_ids"], ["A", "B"])
        self.assertEqual(view["summary"]["flat_dense"]["graded"], 0)
        self.assertTrue(self.seen)
        self.assertTrue(all(len(t) <= ev.WINDOW + 20 for t in self.seen))
        self.assertFalse(any("sky" in t for t in self.seen))
        self.seen.clear()
        self.assertEqual(self.run_case("hybrid")["rows"][0]["retrieved_doc_ids"], ["B", "A"])
        self.assertFalse(self.seen)

    def test_generation_and_review_errors_do_not_invent_labels(self):
        with patch.object(ev.pilot, "generate_answer", side_effect=["sky", RuntimeError("failed")]), \
                patch.object(ev, "binary_judge", side_effect=ValueError("invalid")):
            result = self.run_case("hybrid", "mistral", "qwen")
        s = result["summary"]["flat_embedding_bm25"]
        self.assertEqual((s["errors"], s["graded"], s["source_checked"], result["judge_errors"]), (1, 0, 2, 1))
        self.assertIsNone(s["accuracy_on_graded"])

    def test_judge_only_for_valid_answers(self):
        with patch.object(ev.pilot, "generate_answer", side_effect=["sky", "orange"]) as generate, \
                patch.object(ev, "binary_judge", side_effect=[True, False]):
            result = self.run_case("bm25", "qwen", "mistral")
        self.assertEqual(generate.call_args_list[0].args[1], "blue")
        self.assertEqual(result["summary"]["flat_bm25_retrieval"]["accuracy_on_graded"], 0.5)
        self.assertEqual([r["judge_correct"] for r in result["rows"]], [1, 0])

    def test_graph_mapping_and_missing_rows(self):
        def callback(path, raw, digests):
            rows = [dict(dataset_id="sample", system="ms_graphrag_local", question_id=q["question_id"],
                         status="ok", answer="x", reference_doc_ids=q["source_doc_ids"],
                         retrieved_doc_ids=[], source_mapping="partial", all_reference_docs_retrieved=None)
                    for q in self.data["questions"]]
            raw.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            return {"community_level": 2}
        view = self.run_case("local", "qwen", callback=callback)
        self.assertIsNone(view["run_config"]["top_k"])
        self.assertEqual(view["summary"]["ms_graphrag_local"]["source_checked"], 0)
        def incomplete(path, raw, digests):
            callback(path, raw, digests)
            raw.write_text(raw.read_text().splitlines()[0])
        with self.assertRaises(ValueError):
            self.run_case("local", "qwen", callback=incomplete)

    def test_graph_preset(self):
        template = {"completion_models":{"c":{}}, "embedding_models":{"e":{}},
                    "local_search":{"max_context_tokens":9999}}
        cfg = graph.prepare(template, "mistral:7b")
        self.assertEqual(cfg["completion_models"]["c"]["model"], "mistral:7b")
        self.assertEqual(cfg["embedding_models"]["e"]["api_base"], "http://127.0.0.1:11434/v1")
        self.assertEqual(cfg["chunking"]["size"], 1200)
        self.assertEqual(cfg["local_search"]["max_context_tokens"], 9999)
        self.assertFalse(cfg["cluster_graph"]["use_lcc"])
        with self.assertRaises(ValueError):
            graph.require_index(self.root)

    def test_graph_signature_binds_data_model_and_settings(self):
        settings = self.root / "settings.yaml"
        settings.write_text("a")
        path = self.root / "dataset.json"
        path.write_text("one")
        def make():
            return graph.signature(self.root, path, "mistral:7b", {})
        saved = make()
        settings.write_text("b")
        self.assertNotEqual(saved, make())
        settings.write_text("a")
        path.write_text("two")
        self.assertNotEqual(saved, make())

    def test_input_validation(self):
        for bad in (dict(generate=1), dict(mode="unknown"), dict(judge="unknown"),
                    dict(path="/tmp"), dict(build=True), dict(generate=False),
                    dict(mode="local", generate=False, judge="")):
            self.assertEqual(web.start(self.cfg | bad, v7_dir=self.root)[0], 400)
        for mode in ("bm25", "dense", "hybrid", "local"):
            self.assertEqual(web.plan_v7(self.cfg | dict(mode=mode), self.root)[2], mode)

    def test_missing_ollama_is_actionable(self):
        with patch.object(ev, "urlopen", side_effect=ConnectionError()):
            with self.assertRaisesRegex(RuntimeError, "Ollama"):
                ev.installed_models({ev.EMBED})

    def test_mismatched_dimensions(self):
        with patch.object(ev.pilot, "get_embeddings", return_value=[[1.0], [1.0, 0.0]]):
            with self.assertRaises(ValueError):
                list(ev.cached_vectors(["a","b"], "d", self.root / "db", lambda s: None))
