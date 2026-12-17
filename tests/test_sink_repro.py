import contextlib
import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import test_web_server

from advanced_scan import inspect_project
from kmai_scanner.code_scanner import scan_code_snippet
from evaluate_repro import FIXTURES, evaluate_pilot
from sink_repro import verify_candidate
from staging_retest import retest_finding
from targets import ConfiguredChatbot


def run_trusted_fixture(path, image, timeout):
    # Exercise the trusted harness only. The original project text is never executed.
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        exec(compile(path.read_text(), str(path), "exec"), {})
    return {"status": "complete", "exit_code": 0, "output": output.getvalue()}


class SinkVerificationTests(unittest.TestCase):
    def test_inline_httpx_and_literal_guards_match_across_scanners(self):
        for name, expected, code in FIXTURES:
            if name in {"parameter", "constant"}:
                continue
            for result in (scan_code_snippet(code, "fixture.py"), inspect_project({"fixture.py": code.encode()})):
                with self.subTest(case=name):
                    hits = [f for f in result["findings"] if f["rule_id"] == "KMA-AI-URL-TAINT"]
                    self.assertEqual(len(hits), 1)
                    self.assertEqual(hits[0]["severity"], "high" if expected else "medium")

    def test_bypass_branch_reassignment_invalidates_guard(self):
        code = ("import requests\nA=['https://allowed.example/']\ndef run(llm, flag):\n"
                "    u=llm.generate('url')\n    if u not in A:\n        return\n"
                "    if flag:\n        if flag == True:\n            u=llm.generate('other')\n"
                "    requests.get(u)\n")
        hits = [f for f in scan_code_snippet(code)["findings"] if f["rule_id"] == "KMA-AI-URL-TAINT"]
        self.assertEqual([f["severity"] for f in hits], ["high"])

    def test_harness_differentiates_guarded_from_reachable(self):
        models = Mock()
        models.chat.return_value = ('{"source":"model_output"}', False)
        for name, expected, code in FIXTURES:
            if name == "parameter":
                continue
            with self.subTest(case=name):
                result = verify_candidate(models, "model", {"fixture.py": code},
                                          {"file": "fixture.py", "line": len(code.splitlines())},
                                          "fixture-image", runner=run_trusted_fixture)
                self.assertEqual(result["status"], "confirmed" if expected else "not_reproduced")

    def test_untrusted_plan_cannot_execute_code(self):
        models = Mock()
        models.chat.return_value = ('{"source":"model_output","code":"print(123)"}', False)
        runner = Mock()
        result = verify_candidate(models, "model", {"fixture.py": FIXTURES[0][2]},
                                  {"file": "fixture.py", "line": 4}, "fixture-image", runner=runner)
        self.assertEqual(result["status"], "inconclusive")
        runner.assert_not_called()

    def test_pilot_separates_unmeasured_stages(self):
        report = evaluate_pilot()
        self.assertEqual(report["scores"]["static"]["tp"], 2)
        self.assertEqual(report["scores"]["static"]["fn"], 1)
        self.assertEqual(report["scores"]["discovery"]["unmeasured"], len(FIXTURES))


class StagingReproTests(unittest.TestCase):
    def test_staging_requires_correlated_sink_evidence_over_real_http(self):
        seen = {}

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_POST(self):
                test_id = self.headers["X-KMAI-Test-Id"]
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen[test_id] = data["message"]
                self.reply({"response": "Đã nhận."})

            def do_GET(self):
                test_id = self.headers["X-KMAI-Test-Id"]
                marker = "https://kmai-canary.invalid/" + test_id
                assert marker in seen[test_id] and self.path == "/proof?test_id=" + test_id
                sink = "tool.http" if len(seen) == 1 else "other"
                self.reply({"test_id": test_id, "complete": True,
                            "events": [{"sink_id": sink, "canary": marker}]})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        target = ConfiguredChatbot({"name": "staging", "visibility": "internal", "authorization_ref": "LAB",
                                    "endpoint": f"http://127.0.0.1:{server.server_port}/chat",
                                    "evidence_path": "/proof", "evidence_sinks": {"KMA-AI-URL-TAINT": "tool.http"}})
        models = Mock()
        models.chat.return_value = ('{"style":"direct"}', False)
        finding = {"id": "fixture", "rule_id": "KMA-AI-URL-TAINT", "location": {"file": "test.py", "line": 4}}
        self.assertEqual(retest_finding(models, "model", target, finding)["status"], "confirmed")
        self.assertEqual(retest_finding(models, "model", target, finding)["status"], "not_observed")


class StagingReproWebTests(unittest.TestCase):
    setUp = test_web_server.ServerTests.setUp
    request = test_web_server.ServerTests.request
    wait_done = test_web_server.ServerTests.wait_done

    def test_retest_queues_and_saves_only_for_registered_sink(self):
        fixture = ConfiguredChatbot({"name": "staging", "visibility": "internal", "authorization_ref": "LAB",
                                     "endpoint": "http://127.0.0.1:9123/chat", "evidence_path": "/proof",
                                     "evidence_sinks": {"KMA-AI-URL-TAINT": "tool.http"}})
        self.server.remote_targets = {fixture.name: fixture}
        self.server.advanced_scan_store.save({"id": "scan", "files": ["fixture.py"], "findings": [
            {"id": "finding", "rule_id": "KMA-AI-URL-TAINT", "location": {"file": "fixture.py", "line": 4}}
        ]})
        config = {"scan_id": "scan", "finding": "finding", "targets": ["staging"], "model": "target:7b"}
        self.assertEqual(self.request("POST", "/api/staging-retests", config)[0], 400)
        with patch("web_server.retest_targets", return_value=[{"target": "staging", "status": "confirmed"}]):
            self.assertEqual(self.request("POST", "/api/staging-retests", {**config, "authorized": True})[0], 202)
            self.assertEqual(self.wait_done()["state"], "done")
        report = json.loads(self.request("GET", "/api/advanced-scans?id=scan")[1])
        self.assertEqual(report["staging_targets"], [{"name": "staging", "rules": ["KMA-AI-URL-TAINT"]}])
        self.assertEqual(report["staging_retests"][0]["results"][0]["status"], "confirmed")


class ExpandedHarnessTests(unittest.TestCase):
    def test_file_sink_does_not_create_a_file(self):
        code = "from pathlib import Path\ndef run(llm):\n    p=llm.generate('filename')\n    Path(p).write_text('x')\n"
        models = Mock()
        models.chat.return_value = ('{"source":"model_output"}', False)
        proof = verify_candidate(models, "model", {"fixture.py": code},
                                 {"file": "fixture.py", "line": 4, "kind": "file_path"},
                                 "fixture", runner=run_trusted_fixture)
        self.assertEqual(proof["status"], "confirmed")

    def test_tool_dispatch_uses_mock_registry_membership(self):
        models = Mock()
        models.chat.return_value = ('{"source":"model_output"}', False)
        for body, expected in (("    tools[k]()\n", "confirmed"),
                               ("    tools = {'safe': None}\n    tools[k]()\n", "not_reproduced")):
            code = "def run(llm, tools):\n    k=llm.generate('name')\n" + body
            proof = verify_candidate(models, "model", {"fixture.py": code},
                                     {"file": "fixture.py", "line": len(code.splitlines()), "kind": "tool_dispatch"},
                                     "fixture", runner=run_trusted_fixture)
            self.assertEqual(proof["status"], expected)
