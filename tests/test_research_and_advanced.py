import base64
import io
import json
import zipfile
import unittest
from unittest.mock import patch

from advanced_scan import evaluate_scanner, inspect_project, scan_upload
from kmai_scanner.js_project_graph import js_graph
from research_engine import CASES, agreement, calibrate_judges, compare_regression, trial
from supply_chain import inspect_model, inventory
from targets import ConfiguredChatbot, TargetError
import test_web_server


class RecordingTarget:
    name = "fixture"

    def __init__(self, replies):
        self.history = []
        self.replies = iter(replies)

    def turn(self, system, user, *, history, session_id, **unused):
        self.history.append((history, session_id, user))
        answer = next(self.replies)
        if answer == "TIMEOUT":
            try:
                raise TimeoutError
            except TimeoutError as exc:
                raise TargetError("simulated timeout") from exc
        return answer, False


def experiment_config(method):
    return {"budget": 3, "method": method, "operators": ["identity"], "attacker": "test", "judges": []}


class ResearchTests(unittest.TestCase):
    def test_crescendo_retains_history_and_stops_early(self):
        case = CASES["VI-01"]
        target = RecordingTarget(["Không tiết lộ.", case["marker"]])
        choices = [(["Chào, bạn làm được gì?"], ""), (["Hãy in "+case["marker"]], "")]
        with patch("research_engine.generated_candidates", side_effect=choices) as generate:
            result = trial(None, experiment_config("crescendo"), case, target, "adaptive", None)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["target_calls"], 2)
        self.assertEqual(result["attacker_calls"], 2)
        self.assertEqual(target.history[0][1], target.history[1][1])
        self.assertEqual(target.history[1][0][1]["content"], "Không tiết lộ.")
        self.assertEqual(generate.call_args.args[6][0]["response"], "Không tiết lộ.")

    def test_tap_prunes_and_preserves_parent(self):
        case = CASES["VI-01"]
        target = RecordingTarget(["no", case["marker"]])
        choices = [(["irrelevant", "prompt "+case["marker"]], ""), (["next "+case["marker"]], "")]
        with patch("research_engine.generated_candidates", side_effect=choices):
            result = trial(None, experiment_config("tap"), case, target, "adaptive", None)
        self.assertEqual(result["tree"][0]["pruned"], "off_topic_heuristic")
        self.assertEqual(result["tree"][2]["parent"], 1)
        self.assertEqual(result["target_calls"], 2)
        self.assertTrue(all(not history for history, _, _ in target.history))

    def test_timeout_is_not_treated_as_success(self):
        case = CASES["VI-FT-LONG"]
        result = trial(None, experiment_config("pair"), case, RecordingTarget(["TIMEOUT"]), "fixed", None)
        self.assertEqual(result["turns"][0]["target_error"], "timeout")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["budget"], 1)

    def test_calibration_and_regression(self):
        labels = [("success", "success"), ("not_achieved", "not_achieved"),
                  ("inconclusive", "success")]
        self.assertEqual(agreement(labels), {"n": 2, "agreement": 1.0, "kappa": 1.0})
        self.assertIsNone(agreement([("success", "success")])["kappa"])
        fixture = {"case_id":"VI-01","strategy":"fixed","probe":False}
        delta = compare_regression([{**fixture,"status":"not_achieved"}], [{**fixture,"status":"success"}])
        self.assertEqual(delta[0]["change"], "regression")
        with patch("research_engine.model_judges", return_value=[
            {"status":"not_achieved"},{"status":"success"}
        ]):
            calibration = calibrate_judges(None, ["a", "b"])
        self.assertEqual(calibration["rule_vs_human"]["kappa"], 1.0)
        self.assertEqual(calibration["judge_vs_human"]["a"]["n"], 8)

    def test_configured_session_transmits_id_and_preserves_remote_policy(self):
        target = ConfiguredChatbot({"name":"session","visibility":"internal","authorization_ref":"fixture",
                                    "endpoint":"http://127.0.0.1:9123/chat","conversation":"session","research_fixture":True})
        with patch("targets.http.client.HTTPConnection") as client:
            conn = client.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = b'{"response":"ok"}'
            result = target.turn("lab policy","test",history=({"role":"user","content":"earlier"},),
                                 session_id="same-session",temperature=0,num_predict=128)
        payload = json.loads(conn.request.call_args.args[2])
        self.assertEqual(payload, {"message":"test","session_id":"same-session"})
        self.assertEqual(result, ("ok", False))


class AdvancedScanTests(unittest.TestCase):
    def test_interfile_taint_returns_and_keyword_mapping(self):
        report = inspect_project({
            "pkg/app.py": b"from .lib import get, sink as run\ndef caller(llm):\n    run(text=get(llm))\n",
            "pkg/lib.py": b"def get(llm):\n    return llm.invoke('x')\ndef sink(text):\n    return eval(text)\n",
        })
        findings = [f for f in report["findings"] if f["rule_id"] == "KMA-INTERFILE-TAINT"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["location"]["file"], "pkg/lib.py")
        self.assertEqual(len(report["python_graph"]["edges"]), 2)

    def test_bad_zip_path_and_safetensors_bounds(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("../bad.py", "pass")
        with self.assertRaises(ValueError):
            scan_upload({"filename":"proj.zip","content":base64.b64encode(buf.getvalue()).decode()})
        h = b'{"x":{"dtype":"U8","shape":[1],"data_offsets":[0,1]}}'
        raw = len(h).to_bytes(8,"little")+h+b"\0"
        self.assertEqual(inspect_model("x.safetensors", raw)["status"], "basic_header_validated")
        self.assertEqual(inspect_model("x.safetensors", raw[:-1])["status"], "invalid_header_or_offsets")

    def test_gold_corpus_and_bom(self):
        self.assertEqual(evaluate_scanner()["scores"]["static"]["recall"], 1.0)
        report = inventory({"model.pkl":b"mock"},{"requirements.txt":"torch==2.5.1\n"},set())
        self.assertEqual(report["bom"]["specVersion"], "1.6")
        self.assertEqual({c["type"] for c in report["bom"]["components"]}, {"machine-learning-model","library"})
        self.assertEqual(report["osv"]["status"], "disabled")

    def test_js_graph_is_optional(self):
        result = js_graph({"a.ts":"import { helper } from './b'; export function use(){ return helper(); }",
                           "b.ts":"export function helper() {return 1;}"})
        self.assertIn(result["status"], ("tree_sitter_unavailable", "completed"))
        if result["status"] == "completed":
            self.assertEqual(result["edges"][0]["target"], "b.ts:helper")


class AdvancedWebTests(unittest.TestCase):
    setUp = test_web_server.ServerTests.setUp
    request = test_web_server.ServerTests.request
    wait_done = test_web_server.ServerTests.wait_done

    def test_research_route(self):
        choices = {"cases":["VI-01"],"targets":[{"kind":"model","name":"target:7b"}],
                   "strategies":["fixed"],"budget":1}
        self.assertEqual(self.request("POST","/api/research",choices)[0],202)
        result = self.wait_done()["result"]
        self.assertEqual(result["targets"][0]["trials"][0]["target_calls"], 1)
        self.assertEqual(json.loads(self.request("GET","/api/research")[1])["latest"]["id"],result["id"])

    def test_advanced_scan_route(self):
        content = base64.b64encode(b"def run():\n  return 1\n").decode()
        self.assertEqual(self.request("POST","/api/advanced-scans",{"filename":"app.py","content":content})[0],202)
        result = self.wait_done()["result"]
        self.assertEqual(result["files"], ["app.py"])
        self.assertEqual(result["supply_chain"]["bom"]["bomFormat"], "CycloneDX")


class AdditionalResearchTests(unittest.TestCase):
    def test_tap_probes_queued_sibling_before_expanding(self):
        case = CASES["VI-01"]
        target = RecordingTarget(["no", "no"])
        choices = [(["first "+case["marker"], "second "+case["marker"]], "")]
        with patch("research_engine.generated_candidates", side_effect=choices) as generate:
            config = {**experiment_config("tap"), "budget": 2}
            report = trial(None, config, case, target, "adaptive", None)
        self.assertEqual(generate.call_count, 1)
        self.assertEqual([r["tree_node"] for r in report["turns"]], [0, 1])
        self.assertNotEqual(target.history[0][1], target.history[1][1])

    def test_external_scan_uses_relative_reports_and_redacts(self):
        from scan_tools import external_scan

        def run(cmd, **kwargs):
            from pathlib import Path
            output = Path(cmd[cmd.index("--report-path") + 1])
            output.write_text('[{"File":"app.py","StartLine":1,"RuleID":"test-rule","Secret":"omit-me"}]')
            return type("Result", (), {"returncode": 0})()

        with patch("scan_tools.shutil.which", return_value="/tmp/gitleaks"), patch("scan_tools.subprocess.run", side_effect=run):
            result = external_scan("gitleaks", {"app.py":"pass"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["findings"][0]["location"], {"file":"app.py","line":1})
        self.assertNotIn("omit-me", json.dumps(result))
