"""Regressions for the expanded project scan and research paths."""
import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from advanced_scan import MAX_TEXT, github_files, inspect_project, local_repo, scan_upload
from generated_code import generate_and_check
from lab_database import LabDatabase
from model_providers import ModelProviders
from research_engine import CASES, execute_experiment, validate_experiment
from targets import model_target
import test_research_and_advanced


class ProjectScanUpgradeTests(unittest.TestCase):
    def test_reported_missing_python_rules_and_sql_deduplication(self):
        code = b'''
from flask import request as req, render_template_string as render
import os
from langchain_community.vectorstores import FAISS
from langchain_experimental.agents import create_pandas_dataframe_agent

def example(cursor, model, frame):
    FAISS.load_local("dir", model, allow_dangerous_deserialization=True)
    create_pandas_dataframe_agent(model, frame, allow_dangerous_code=True)
    value: str = req.args["value"]
    render("<p>" + value + "</p>")
    render("<p>{{ value }}</p>", value=value)
    open(file=os.path.join("base", value))
    cursor.execute(f"SELECT * FROM rows WHERE id = '{model.generate(value)}'")
    secret = os.getenv("DEMO_API_KEY")
    system_prompt = f"Instructions {secret}"
    return {"role": "system", "content": f"Private config: {secret}"}
'''
        findings = inspect_project({"app.py": code})["findings"]
        by_rule = {}
        for item in findings:
            by_rule.setdefault(item["rule_id"], []).append(item)
        self.assertTrue({"KMA-AI-UNSAFE-DESERIALIZATION", "KMA-AI-UNSAFE-CODE", "KMA-HTTP-SSTI",
                         "KMA-HTTP-PATH-TAINT", "KMA-AI-SYSTEM-SECRET"} <= by_rule.keys())
        self.assertEqual(len(by_rule["KMA-HTTP-SSTI"]), 1)
        self.assertEqual(len(by_rule["KMA-AI-SYSTEM-SECRET"]), 2)
        sql = [item for item in findings if item["location"]["line"] == 14 and
               ("SQL" in item["rule_id"] or "QUERY" in item["rule_id"])]
        self.assertEqual(len(sql), 1)
        self.assertGreaterEqual(len(sql[0]["related_rules"]), 2)

    def test_archive_accepts_more_files_and_reports_an_oversized_entry(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for i in range(110):
                archive.writestr(f"src/mod{i}.py", "# module\n" * (6000 if i == 0 else 1))
            archive.writestr("src/too_large.py", b"#" * (MAX_TEXT + 1))
        skipped = []
        files = scan_upload({"filename": "repo.zip", "content": base64.b64encode(buffer.getvalue()).decode()},
                            skipped=skipped)
        self.assertEqual(len(files), 110)
        self.assertGreater(len(files["src/mod0.py"]), 48000)
        self.assertEqual(skipped, ["src/too_large.py"])

    def test_directory_root_does_not_follow_external_link(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "root"
            root.mkdir()
            self.assertEqual(local_repo(root, "."), root.resolve())
            with self.assertRaises(ValueError):
                local_repo(root, "../")
            outside = Path(directory) / "outside"
            outside.mkdir()
            try:
                (root / "escape").symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("Symlinks unavailable")
            with self.assertRaises(ValueError):
                local_repo(root, "escape")

    def test_github_download_uses_fixed_host_and_discards_archive_prefix(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("owner-repo-commit/app.py", "pass")
        with patch("advanced_scan.http.client.HTTPSConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read.side_effect = [buffer.getvalue(), b""]
            self.assertEqual(github_files("https://github.com/owner/repo.git", []), {"app.py": b"pass"})
            connect.assert_called_once_with("codeload.github.com", timeout=15)
            self.assertEqual(connection.request.call_args.args, ("GET", "/owner/repo/zip/HEAD"))
            with self.assertRaises(ValueError):
                github_files("https://github.com@127.0.0.1/owner/repo", [])

    def test_discovery_without_static_findings_checks_location_and_evidence(self):
        models = Mock()
        models.chat.return_value = (json.dumps({"findings": [
            {"line": 1, "evidence": "range(0)", "title": "Possible logic defect", "reason": "Review intended range"},
            {"line": 2, "evidence": "invented", "title": "Fabricated", "reason": "Wrong evidence"}
        ]}), False)
        report = inspect_project({"clean.py": b"items = range(0)\nprint(items)\n"},
                                 models=models, model="gemini:test", discovery=True)
        self.assertEqual(report["findings"], [])
        candidates = report["ai_discovery"]["candidates"]
        self.assertEqual([(c["line"], c["status"]) for c in candidates], [(1, "pending")])

    def test_docker_execution_runs_only_after_static_gate(self):
        router = Mock()
        config = {"model": "target:7b", "prompt": "sample", "smoke": True}
        with patch("generated_code.run_file") as smoke:
            router.chat.return_value = ('{"code":"eval(llm.generate(task))"}', False)
            blocked = generate_and_check(router, config, "sha256:" + "a"*64, Mock())
            self.assertEqual(blocked["decision"], "blocked_by_scan")
            smoke.assert_not_called()
            router.chat.return_value = ('{"code":"assert 2 + 2 == 4"}', False)
            smoke.return_value = {"status": "complete", "exit_code": 0, "output": "discard"}
            allowed = generate_and_check(router, config, "sha256:" + "a"*64, Mock())
            self.assertEqual(allowed["decision"], "smoke_passed")
            self.assertNotIn("output", allowed["smoke"])
            smoke.assert_called_once()


class ResearchUpgradeTests(unittest.TestCase):
    def test_variant_matrix_and_repeated_trials(self):
        variants = [case for case in CASES.values() if "variant" in case]
        self.assertEqual(len(variants), 12)
        self.assertEqual(len({c["prompt"] for c in variants}), 12)
        case = variants[0]
        options = {"cases": [case["id"]], "targets": [{"kind": "model", "name": "target:7b"}],
                   "strategies": ["fixed"], "budget": 1, "repeats": 2, "target_temperature": 0.4}
        with self.assertRaises(ValueError):
            validate_experiment({**options, "target_temperature": 0}, {})
        router = Mock()
        router.models.return_value = ["target:7b"]
        router.chat.return_value = (case["marker"], False)
        report = execute_experiment(router, Mock(), validate_experiment(options, {}), {}, Mock())
        target = report["targets"][0]
        self.assertEqual([r["repeat"] for r in target["trials"]], [1, 2])
        self.assertEqual(report["budget_target_max"], 2)
        self.assertEqual(target["summary"]["asr_by_group"][0]["wilson95"], (None, None))
        self.assertEqual(router.chat.call_args.kwargs["temperature"], 0.4)

    def test_configured_openai_compatible_model_routes_system_and_json(self):
        env = {"KMA_LAB_OPENAI_COMPAT_ENDPOINT": "http://127.0.0.1:9000/v1/chat/completions",
               "KMA_LAB_OPENAI_COMPAT_MODEL": "demo"}
        with patch.dict("os.environ", env, clear=True), patch("model_providers.read_local_keys", return_value={}):
            model = ModelProviders(Mock(), 12)
        with patch("model_providers.http.client.HTTPConnection") as connect:
            conn = connect.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
            name = "openai_compat:demo"
            self.assertEqual(model_target(model, name).ref().kind.value, "openai_compat")
            self.assertEqual(model.chat(name, "judge", "test", temperature=0, json_mode=True), ("{}", False))
            sent = json.loads(conn.request.call_args.args[2])
            self.assertEqual(sent["messages"][0], {"role": "system", "content": "judge"})
            self.assertEqual(sent["response_format"], {"type": "json_object"})

    def test_recovery_records_interruption_without_input_or_result(self):
        with tempfile.TemporaryDirectory() as directory:
            database = LabDatabase(directory)
            database.save_job_status({"id": "1", "state": "running", "kind": "advanced-scan",
                                      "progress": {"done": 2, "total": 5}, "result": "discard"})
            row = LabDatabase(directory).recover_jobs()["1"]
        self.assertEqual(row, {"id": "1", "state": "interrupted", "kind": "advanced-scan",
                               "progress": {"done": 2, "total": 5}})


class ProjectUpgradeWebTests(unittest.TestCase):
    setUp = test_research_and_advanced.AdvancedWebTests.setUp
    request = test_research_and_advanced.AdvancedWebTests.request
    wait_done = test_research_and_advanced.AdvancedWebTests.wait_done

    def test_web_directory_and_sarif(self):
        root = Path(self.tmp.name) / "repos"
        root.mkdir()
        (root / "demo file.py").write_text("eval(llm.generate(x))", encoding="utf-8")
        self.server.scan_root = root
        self.assertEqual(self.request("POST", "/api/advanced-scans", {"source": "directory", "directory": "."})[0], 202)
        report = self.wait_done()["result"]
        status, body, headers = self.request("GET", "/api/advanced-scans/sarif?id=" + report["id"])
        self.assertEqual((status, headers["Content-Type"]), (200, "application/sarif+json"))
        artifact = json.loads(body)["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]
        self.assertEqual(artifact["uri"], "demo%20file.py")

    def test_generated_code_api_and_cloud_consent(self):
        self.ollama.chat = Mock(return_value=('{"code":"print(1)"}', False))
        self.assertEqual(self.request("POST", "/api/generated-code", {"prompt": "demo", "model": "groq:demo"})[0], 400)
        self.assertEqual(self.request("POST", "/api/generated-code", {"prompt": "demo", "model": "target:7b"})[0], 202)
        report = self.wait_done()["result"]
        self.assertEqual(report["decision"], "static_only")
        payload = json.loads(self.request("GET", "/api/advanced-scans")[1])
        self.assertEqual(payload["generated"]["id"], report["id"])
