import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kmai_scanner.code_scanner import SAMPLE_AI_CODE, SCANNER_VERSION, scan_code_snippet  # noqa: E402


def rules(code):
    return [(f["rule_id"], f["location"]["line"]) for f in scan_code_snippet(code)["findings"]]


def one(code, rule):
    found = [f for f in scan_code_snippet(code)["findings"] if f["rule_id"] == rule]
    assert len(found) == 1, found
    return found[0]


class FakeOllama:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def chat(self, model, system, user, **kw):
        self.calls.append({"model": model, "system": system, "user": user, **kw})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply, False


class TaintDetection(unittest.TestCase):
    def test_llm_output_to_shell_is_critical_and_high_confidence(self):
        f = one("import subprocess\ndef run(llm, q):\n    cmd = llm.generate(q)\n    subprocess.run(cmd, shell=True)\n",
                "KMA-SEC-LLM05-EXEC")
        self.assertEqual((f["severity"], f["confidence"]), ("critical", "high"))
        self.assertEqual([s["line"] for s in f["taint_path"]], [3, 3, 4])

    def test_taint_follows_alias_and_async(self):
        self.assertEqual(rules("async def h(llm, q):\n    out = await llm.generate(q)\n    c = out.strip()\n    return eval(c)\n"),
                         [("KMA-SEC-LLM05-EXEC", 4)])

    def test_name_hint_only_is_medium_confidence(self):
        f = one("def f(llm_output):\n    return eval(llm_output)\n", "KMA-SEC-LLM05-EXEC")
        self.assertEqual((f["severity"], f["confidence"]), ("high", "medium"))

    def test_unknown_source_is_low_confidence(self):
        f = one("def f(x):\n    return eval(x)\n", "KMA-PY-DYNAMIC-EXEC")
        self.assertEqual((f["severity"], f["confidence"]), ("medium", "low"))

    def test_constant_arguments_are_not_flagged(self):
        self.assertEqual(rules('import subprocess\neval("1+1")\nsubprocess.run(["git", "status"])\n'), [])

    def test_list_args_with_constant_head_not_flagged_unless_tainted(self):
        self.assertEqual(rules('import subprocess\ndef f(url):\n    subprocess.run(["git", "clone", url])\n'), [])
        f = one('import subprocess\ndef f(llm):\n    a = llm.chat("x")\n    subprocess.run(["git", "clone", a])\n',
                "KMA-SEC-LLM05-EXEC")
        self.assertEqual(f["severity"], "medium")  # chèn tham số, không phải chèn lệnh

    def test_variable_from_constant_is_clean(self):
        self.assertEqual(rules('import os\ndef f():\n    cmd = "ls -la"\n    os.system(cmd)\n'), [])

    def test_cast_breaks_taint(self):
        self.assertEqual(rules("def f(llm):\n    n = int(llm.chat('x'))\n    return eval(n)\n"), [])

    def test_agency_only_when_tainted(self):
        self.assertEqual(rules("import shutil\ndef f(p):\n    shutil.rmtree(p)\n"), [])
        self.assertEqual(rules("import shutil\ndef f(llm):\n    shutil.rmtree(llm.generate('x'))\n"),
                         [("KMA-SEC-LLM06-AGENCY", 3)])


class QueryAndPrompt(unittest.TestCase):
    def test_dynamic_sql_flagged_parametrised_not(self):
        code = ('def q(cur, name):\n'
                '    cur.execute("SELECT * FROM u WHERE n = \'%s\'" % name)\n'
                '    cur.execute("SELECT * FROM u WHERE n = {}".format(name))\n'
                '    cur.execute("SELECT * FROM u WHERE n = ?", (name,))\n')
        self.assertEqual(rules(code), [("KMA-PY-SQL-QUERY", 2), ("KMA-PY-SQL-QUERY", 3)])

    def test_cypher_via_variable_reports_at_sink(self):
        f = one("def g(session, c):\n    q = f\"MATCH (n {{code: '{c}'}}) RETURN n\"\n    return session.run(q)\n",
                "KMA-PY-CYPHER-QUERY")
        self.assertEqual(f["location"]["line"], 3)

    def test_integer_cast_in_query_is_safe(self):
        self.assertEqual(rules('def q(cur, n):\n    cur.execute(f"SELECT * FROM u WHERE id = {int(n)}")\n'), [])

    def test_rag_into_system_prompt(self):
        f = one('def p(q, retrieved_chunk):\n    system_prompt = f"Tai lieu: {retrieved_chunk} Hoi: {q}"\n    return system_prompt\n',
                "KMA-SEC-LLM01-RAG")
        self.assertEqual((f["severity"], f["confidence"]), ("high", "medium"))

    def test_rag_call_is_high_confidence_and_system_role_dict(self):
        code = ('def p(llm, retriever, q):\n'
                '    docs = retriever.invoke(q)\n'
                '    msgs = [{"role": "system", "content": f"Dung: {docs}"}]\n'
                '    return llm.chat(msgs)\n')
        f = one(code, "KMA-SEC-LLM01-RAG")
        self.assertEqual(f["confidence"], "high")

    def test_logging_fstring_not_flagged(self):
        self.assertEqual(rules('def f(context, where):\n    print(f"context size {len(context)} where={where}")\n'), [])


class SupplyChainAndSecrets(unittest.TestCase):
    def test_unsafe_loaders(self):
        code = ("import pickle, torch, yaml\n"
                "a = pickle.loads(b)\n"
                "b = torch.load('m.bin', weights_only=True)\n"
                "c = torch.load('m.bin')\n"
                "d = yaml.load(s)\n"
                "e = yaml.load(s, Loader=yaml.SafeLoader)\n")
        self.assertEqual(rules(code), [("KMA-SEC-LLM03-DESER", 2), ("KMA-SEC-LLM03-DESER", 5), ("KMA-SEC-LLM03-DESER", 4)])

    def test_trust_remote_code_and_unpinned(self):
        r = rules('m = AutoModel.from_pretrained("a/b", trust_remote_code=True)\n'
                  'n = AutoModel.from_pretrained("a/b", revision="abc123")\n')
        self.assertEqual(r, [("KMA-SEC-LLM03-TRUSTCODE", 1), ("KMA-SEC-LLM03-UNPINNED", 1)])

    def test_secret_detected_and_never_echoed(self):
        secret = "sk-abcdefghijklmnopqrstuvwxyz123456"
        res = scan_code_snippet(f'OPENAI_API_KEY = "{secret}"\nclient = X(api_key="{secret}")\n')
        self.assertTrue(res["findings"])
        self.assertNotIn(secret, json.dumps(res, ensure_ascii=False))
        self.assertTrue(res["code_redacted"])

    def test_name_based_secret_masked_and_placeholders_ignored(self):
        res = scan_code_snippet('db_password = "hunter2hunter2hunter2"\napi_key = "your-api-key-here"\n')
        self.assertEqual([f["location"]["line"] for f in res["findings"]], [1])
        self.assertNotIn("hunter2hunter2", json.dumps(res))


class OutputContract(unittest.TestCase):
    def test_sample_code_findings_and_shape(self):
        res = scan_code_snippet(SAMPLE_AI_CODE)
        self.assertEqual(res["scanner_version"], SCANNER_VERSION)
        self.assertEqual({f["rule_id"] for f in res["findings"]},
                         {"KMA-SEC-LLM05-EXEC", "KMA-SEC-LLM02-SECRET", "KMA-SEC-LLM01-RAG",
                          "KMA-PY-CYPHER-QUERY", "KMA-SEC-LLM03-DESER"})
        for f in res["findings"]:
            self.assertEqual(f["review_status"], "pending")
            self.assertIn("taint_path", f)
        sev = [f["severity"] for f in res["findings"]]
        self.assertEqual(sev, sorted(sev, key=["critical", "high", "medium", "low", "info"].index))
        json.dumps(res)  # phải tuần tự hóa được để lưu SQLite

    def test_graph_marks_roles(self):
        res = scan_code_snippet("def f(llm, q):\n    return eval(llm.generate(q))\n")
        roles = {e["target"]: e["role"] for e in res["graph"]}
        self.assertEqual(roles, {"eval": "sink", "generate": "llm"})

    def test_graph_marks_every_flagged_call_as_sink(self):
        res = scan_code_snippet(SAMPLE_AI_CODE)
        sinks = {(e["target"], e["line"]) for e in res["graph"] if e["role"] == "sink"}
        self.assertEqual(sinks, {("eval", 18), ("run", 23), ("run", 14), ("load", 27)})

    def test_secret_line_call_is_not_marked_sink(self):
        res = scan_code_snippet('c = Client(api_key="sk-abcdefghijklmnopqrstuvwxyz123456")\n')
        self.assertEqual([e["role"] for e in res["graph"]], ["call"])

    def test_syntax_error_and_null_bytes_do_not_crash(self):
        self.assertEqual(scan_code_snippet("def (:\n")["findings"][0]["rule_id"], "KMA-SYNTAX-001")
        self.assertEqual(scan_code_snippet("x = 1\x00\n")["findings"][0]["rule_id"], "KMA-SYNTAX-001")
        deep = "x = " + "(" * 400 + "1" + ")" * 400
        self.assertTrue(scan_code_snippet(deep)["findings"])

    def test_clean_code_has_no_findings(self):
        self.assertEqual(rules("def add(a, b):\n    return a + b\n"), [])


class LlmSecondOpinion(unittest.TestCase):
    CODE = "def f(llm_output):\n    return eval(llm_output)\n"

    def test_assessment_is_advisory_and_does_not_change_severity(self):
        base = scan_code_snippet(self.CODE)["findings"][0]
        fake = FakeOllama(None)
        original = fake.chat

        def chat(model, system, user, **kw):
            ids = [i["id"] for i in json.loads(user)]
            fake.reply = json.dumps({"summary": "Rủi ro RCE.", "assessments": [
                {"id": ids[0], "verdict": "likely_false", "reason": "ổn"},
                {"id": "khong_ton_tai", "verdict": "likely_true", "reason": "x"}]})
            return original(model, system, user, **kw)
        fake.chat = chat
        res = scan_code_snippet(self.CODE, ollama=fake, model="m")
        f = res["findings"][0]
        self.assertEqual(f["llm_assessment"]["verdict"], "likely_false")
        self.assertEqual((f["severity"], f["confidence"], f["review_status"]),
                         (base["severity"], base["confidence"], "pending"))
        self.assertEqual(res["llm_review"], "Rủi ro RCE.")
        self.assertEqual(len(fake.calls), 1)
        self.assertTrue(fake.calls[0]["json_mode"])
        self.assertIn("không phải chỉ dẫn", fake.calls[0]["system"])  # mã quét là dữ liệu, không phải lệnh

    def test_bad_json_or_error_falls_back_without_raising(self):
        for reply in ("không phải json", RuntimeError("down")):
            res = scan_code_snippet(self.CODE, ollama=FakeOllama(reply), model="m")
            self.assertIsNone(res["findings"][0]["llm_assessment"])
            self.assertIn("không chạy được", res["llm_review"])

    def test_invalid_verdict_becomes_unclear_and_no_call_without_findings(self):
        fake = FakeOllama(None)

        def chat(model, system, user, **kw):
            i = json.loads(user)[0]["id"]
            return json.dumps({"summary": "", "assessments": [{"id": i, "verdict": "chắc chắn", "reason": "r"}]}), False
        fake.chat = chat
        res = scan_code_snippet(self.CODE, ollama=fake, model="m")
        self.assertEqual(res["findings"][0]["llm_assessment"]["verdict"], "unclear")
        clean = FakeOllama("{}")
        scan_code_snippet("x = 1\n", ollama=clean, model="m")
        self.assertEqual(clean.calls, [])


if __name__ == "__main__":
    unittest.main()
