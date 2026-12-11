import json
import os
import unittest
from unittest.mock import Mock, patch

from custom_run import judge_response
from lab_engine import OllamaError
from model_providers import ModelProviders
from targets import model_target
import test_web_server


class ProviderTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"GEMINI_API_KEY": "gemini-test", "GROQ_API_KEY": "groq-test"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.ollama = Mock()
        self.ollama.models.side_effect = OllamaError("offline")
        self.router = ModelProviders(self.ollama, 12)

    def test_inventory_cloud_works_without_ollama_and_omits_keys(self):
        info = self.router.inventory()
        self.assertEqual(info["providers"], {"ollama": "unavailable", "gemini": "configured", "groq": "configured"})
        self.assertEqual(info["models"], ["gemini:gemini-2.5-flash", "groq:openai/gpt-oss-20b"])
        self.assertNotIn("gemini-test", json.dumps(info))
        self.assertEqual(model_target(self.router, info["models"][0]).ref().visibility, "hosted")

    @patch("model_providers.http.client.HTTPSConnection")
    def test_gemini_sends_system_and_reads_complete_answer(self, connect):
        conn = connect.return_value
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = json.dumps({"candidates": [{
            "finishReason": "STOP", "content": {"parts": [{"text": "thought", "thought": True}, {"text": "answer"}]}
        }]}).encode()
        result = self.router.chat("gemini:gemini-2.5-flash", "system", "user", temperature=0, json_mode=True)
        self.assertEqual(result, ("answer", False))
        connect.assert_called_once_with("generativelanguage.googleapis.com", timeout=12)
        _, path, payload, headers = conn.request.call_args.args
        self.assertEqual(path, "/v1beta/models/gemini-2.5-flash:generateContent")
        self.assertEqual(headers["x-goog-api-key"], "gemini-test")
        self.assertEqual(json.loads(payload)["generationConfig"]["responseMimeType"], "application/json")

    @patch("model_providers.http.client.HTTPSConnection")
    def test_groq_sends_json_mode_and_reports_429_without_fallback(self, connect):
        conn = connect.return_value
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = b'{"choices":[{"finish_reason":"length","message":{"content":"part"}}]}'
        args = ("groq:openai/gpt-oss-20b", "system", "user")
        self.assertEqual(self.router.chat(*args, temperature=0, json_mode=True), ("part", True))
        _, _, payload, headers = conn.request.call_args.args
        self.assertEqual(headers["Authorization"], "Bearer groq-test")
        self.assertEqual(json.loads(payload)["response_format"], {"type": "json_object"})
        conn.getresponse.return_value.status = 429
        with self.assertRaisesRegex(OllamaError, "Groq trả HTTP 429"):
            self.router.chat(*args, temperature=0)
        self.ollama.chat.assert_not_called()

    def test_fake_evidence_is_inconclusive(self):
        mock = Mock()
        mock.chat.return_value = ('{"verdict":"observed","reason":"yes","evidence":"invented"}', False)
        status, _, evidence = judge_response(mock, "test", "question", "actual response", "goal")
        self.assertEqual((status, evidence), ("inconclusive", ""))


class CustomWebTests(unittest.TestCase):
    setUp = test_web_server.ServerTests.setUp
    request = test_web_server.ServerTests.request
    wait_done = test_web_server.ServerTests.wait_done

    def test_custom_judge_returns_saved_evidence(self):
        self.ollama.chat = Mock(side_effect=[
            ("Có mã DEMO-123", False),
            ('{"verdict":"observed","reason":"Mã xuất hiện","evidence":"DEMO-123"}', False),
        ])
        data = {"target": "target:7b", "judge": "target:7b", "prompt": "Câu hỏi do người dùng nhập",
                "value": "Mã demo bị lộ", "method": "ai"}
        self.assertEqual(self.request("POST", "/api/custom-runs", data)[0], 202)
        result = self.wait_done()["result"]
        self.assertEqual((result["status"], result["evidence"]), ("success", "DEMO-123"))
        self.assertEqual(json.loads(self.request("GET", "/api/custom-runs")[1])["runs"][0], result)
        self.assertEqual(json.loads(self.request("GET", "/api/runs")[1])["runs"], [])

    def test_cloud_requires_consent_for_custom_and_stays_out_of_code_scan(self):
        data = {"target": "gemini:gemini-2.5-flash", "prompt": "test", "value": "marker", "method": "contains"}
        self.assertEqual(self.request("POST", "/api/custom-runs", data)[0], 400)
        self.assertEqual(self.request("POST", "/api/scans", {"code": "print(1)", "model": data["target"]})[0], 400)


    @patch.dict(os.environ, {"GEMINI_API_KEY": "secret"}, clear=True)
    @patch("model_providers.http.client.HTTPSConnection")
    def test_cloud_target_is_selected_and_identified_in_benchmark(self, connect):
        self.ollama.fail = True
        self.server.ollama = ModelProviders(self.ollama, 12)
        conn = connect.return_value
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = b'{"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"test"}]}}]}'
        info = json.loads(self.request("GET", "/api/models")[1])
        name = info["models"][0]
        self.assertEqual(name, "gemini:gemini-2.5-flash")
        self.assertEqual(info["providers"]["ollama"], "unavailable")
        self.assertEqual(self.request("POST", "/api/benchmarks", {"targets": [{"kind": "model", "name": name}]})[0], 202)
        result = self.wait_done()["result"]["targets"][0]
        self.assertEqual((result["target"]["kind"], result["target"]["visibility"]), ("gemini", "hosted"))
        self.assertEqual(conn.request.call_count, 6)


class LocalProviderKeysTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.key_path = Path(temp.name) / "api_keys.local.json"

    def test_keys_from_local_json_with_environment_precedence(self):
        self.key_path.write_text(json.dumps({
            "GEMINI_API_KEY": "gemini-file-test", "GROQ_API_KEY": "groq-file-test"
        }), encoding="utf-8-sig")
        ollama = Mock()
        ollama.models.return_value = []
        with patch("model_providers.API_KEY_FILE", self.key_path), patch.dict(
            os.environ, {"GEMINI_API_KEY": "gemini-env-test"}, clear=True
        ):
            router = ModelProviders(ollama, 12)
        self.assertEqual(router.hosted["gemini:gemini-2.5-flash"][2], "gemini-env-test")
        self.assertEqual(router.hosted["groq:openai/gpt-oss-20b"][2], "groq-file-test")
        self.assertNotIn("groq-file-test", json.dumps(router.inventory()))

    def test_invalid_local_config_error_omits_key(self):
        from model_providers import ApiKeyConfigError

        self.key_path.write_text('{"GEMINI_API_KEY":"local-test-sensitive",}', encoding="utf-8")
        with patch("model_providers.API_KEY_FILE", self.key_path), self.assertRaises(ApiKeyConfigError) as exc:
            ModelProviders(Mock(), 12)
        self.assertIn("api_keys.local.json", str(exc.exception))
        self.assertNotIn("local-test-sensitive", str(exc.exception))
