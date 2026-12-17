import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from advanced_scan import graph_slice, inspect_project
from kmai_scanner.code_scanner import scan_code_snippet
from lab_database import LEGACY_FILES, LabDatabase
from lab_engine import RunStore
from model_providers import ModelProviders
from sandbox_smoke import create_command
from structured_outputs import JUDGE_SCHEMA
import test_web_server


class MaintenanceTests(unittest.TestCase):
    def test_transactional_migration_preserves_each_namespace_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for kind, filename in LEGACY_FILES.items():
                RunStore(root / filename).save({"id": "same", "label": kind})
            for _ in range(2):
                database = LabDatabase(root)
                for kind, filename in LEGACY_FILES.items():
                    self.assertEqual(database.store(kind).recent(), [{"id": "same", "label": kind}])
                    self.assertTrue((root / filename).is_file())
            with database.connection() as con:
                self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(database.report_inputs({"research": "same", "advanced-scan": "same"})["research"]["label"],
                             "research")

    def test_failed_migration_does_not_commit_partial_import(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            RunStore(root / LEGACY_FILES["direct"]).save({"id": "record"})
            corrupt = root / LEGACY_FILES["research"]
            corrupt.write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "research.sqlite3"):
                LabDatabase(root)
            corrupt.unlink()
            self.assertEqual(LabDatabase(root).store("direct").get("record")["id"], "record")

    def test_legacy_openai_exec_and_http_rules(self):
        code = """import openai
import subprocess
import requests
from flask import request
@app.route("/submit", methods=["POST"])
def run():
    response = openai.ChatCompletion.create()
    exec(response)
    subprocess.run(response, shell=True)
    url = request.args.get("url")
    requests.get(url, verify=False)
"""
        rows = scan_code_snippet(code)["findings"]
        self.assertEqual(sum(row["severity"] == "critical" and row["rule_id"] == "KMA-SEC-LLM05-EXEC"
                             for row in rows), 2)
        self.assertTrue({"KMA-HTTP-TLS-VERIFY", "KMA-HTTP-SSRF", "KMA-HTTP-ROUTE-AUTH"}.issubset(
            {row["rule_id"] for row in rows}))

    def test_js_taint_resolves_two_esm_files_when_optional_parser_is_installed(self):
        files = {"a.ts": b"import {sink as run} from './b'; export async function go(client:any){"
                         b" const x=await client.chat.completions.create({}); return run(x); }",
                 "b.ts": b"export function sink(text:string){ return eval(text); }"}
        report = inspect_project(files)
        if report["js_graph"]["status"] == "tree_sitter_unavailable":
            self.skipTest("Optional Tree-sitter bindings are unavailable")
        findings = [f for f in report["findings"] if f["rule_id"] == "KMA-JS-ESM-TAINT"]
        self.assertEqual(findings[0]["location"], {"file": "b.ts", "line": 1})

    def test_graph_slice_ignores_disconnected_symbols_and_limits_width(self):
        allowed, edges = graph_slice({"edges": [{"source": "root", "target": f"n{i:02}"} for i in range(30)]
                                                 + [{"source": "other", "target": "distant"}]}, {"root"})
        self.assertEqual(len(allowed), 12)
        self.assertEqual(len(edges), 11)
        self.assertNotIn("other", allowed)

    def test_provider_payload_uses_schema_where_supported(self):
        from unittest.mock import patch
        import os
        with patch.dict(os.environ, {"GEMINI_API_KEY":"fake","GROQ_API_KEY":"fake"}, clear=True):
            router = ModelProviders(Mock(), 10)
        router.request = Mock(return_value=("{}", False))
        router.chat("gemini:gemini-2.5-flash", "", "", temperature=0, json_mode=True, output_schema=JUDGE_SCHEMA)
        self.assertEqual(router.request.call_args.args[-1]["generationConfig"]["responseJsonSchema"], JUDGE_SCHEMA)
        router.chat("groq:openai/gpt-oss-20b", "", "", temperature=0, json_mode=True, output_schema=JUDGE_SCHEMA)
        self.assertEqual(router.request.call_args.args[-1]["response_format"]["type"], "json_schema")

    def test_sandbox_command_rejects_mutable_tag_and_never_mounts_host_files(self):
        with self.assertRaises(ValueError):
            create_command("docker", "test", "python:latest")
        command = create_command("docker", "test", "sha256:" + "f"*64)
        self.assertIn("--network=none", command)
        self.assertIn("--read-only", command)
        self.assertNotIn("--mount", command)


class MaintenanceWebTests(unittest.TestCase):
    setUp = test_web_server.ServerTests.setUp
    request = test_web_server.ServerTests.request
    wait_done = test_web_server.ServerTests.wait_done

    def test_cancel_running_job_does_not_save_result(self):
        gate = threading.Event()
        self.ollama.gate = gate
        self.addCleanup(gate.set)
        status, body, _ = self.request("POST", "/api/runs", self.config)
        self.assertEqual(status, 202)
        job_id = json.loads(body)["job"]["id"]
        deadline = time.monotonic()+2
        while not self.ollama.calls and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(self.ollama.calls)
        _, raw, _ = self.request("POST", "/api/job/cancel", {"id": job_id})
        self.assertEqual(json.loads(raw)["job"]["state"], "cancelling")
        gate.set()
        self.assertEqual(self.wait_done()["state"], "cancelled")
        self.assertEqual(self.store.recent(), [])

    def test_history_and_html_report_only_include_selected_results(self):
        database = self.server.database
        record = {"id":"old", "created_at":"old-date", "config":{"attacker":"a","judges":[]},
                  "targets":[{"name":"<target>", "provider":"ollama",
                              "summary":{"asr_by_group":[],"fault_tolerance":{"passed":1,"n":1}}}]}
        database.store("research").save(record)
        database.store("research").save({**record,"id":"latest"})
        database.store("advanced-scan").save({"id":"scan", "files":["app.py"], "findings":[]})
        status, raw, _ = self.request("GET", "/api/research?id=old")
        self.assertEqual(status, 200)
        response = json.loads(raw)
        self.assertEqual(response["latest"]["id"], "old")
        self.assertEqual([row["id"] for row in response["history"]], ["latest", "old"])
        status, html, headers = self.request("GET", "/api/report?research=old&scan=scan&target=0")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn(b"&lt;target&gt;", html)
        self.assertNotIn(b"<target>", html)
