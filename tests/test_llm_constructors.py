import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kmai_scanner.code_scanner import scan_code_snippet
from kmai_scanner.project_graph import python_project_graph
from lab_database import LabDatabase
from lab_engine import RunStore

SOURCES = {
    "openai-client": ("from openai import OpenAI\nbackend = OpenAI()\n", "backend.chat.completions.create(messages=[])"),
    "openai-legacy": ("import openai\n", "openai.ChatCompletion.create(messages=[])"),
    "ollama": ("import ollama\n", "ollama.chat(messages=[])"),
    "chain": ("", "chain.invoke(prompt)"),
    "predict": ("", "llm.predict(prompt)"),
    "generate": ("", "llm.generate(prompt)"),
    "langchain-callable": ("from langchain.llms import OpenAI as Legacy\nllm = Legacy()\n", "llm(prompt)"),
}


class ConstructorTaintTests(unittest.TestCase):
    def finding(self, code, rule_id="KMA-SEC-LLM05-EXEC"):
        return next(f for f in scan_code_snippet(code)["findings"] if f["rule_id"] == rule_id)

    def test_seven_model_call_styles_reach_each_dangerous_sink(self):
        for name, (setup, call) in SOURCES.items():
            for sink in ("eval(result)", "exec(result)", "subprocess.run(result, shell=True)"):
                with self.subTest(source=name, sink=sink):
                    item = self.finding(f"import subprocess\n{setup}result = {call}\n{sink}\n")
                    self.assertEqual((item["severity"], item["confidence"]), ("critical", "high"))
                    self.assertEqual(item["category"], "LLM05")

    def test_direct_call_tracks_import_alias_and_typed_instance_alias(self):
        item = self.finding(
            "import langchain_openai as providers\n"
            "Ctor = providers.ChatOpenAI\n"
            "backend: object = Ctor()\n"
            "assistant = backend\n"
            "eval(assistant(prompt).content)\n"
        )
        self.assertEqual(item["severity"], "critical")
        self.assertIn("langchain_openai.ChatOpenAI", item["taint_path"][0]["note"])

    def test_lookalike_rebinding_and_shadowed_parameter_do_not_raise_severity(self):
        examples = (
            "from internal import OpenAI\nllm = OpenAI()\neval(llm(prompt))",
            "from openai import OpenAI\nllm = OpenAI()\neval(llm(prompt))",
            "from langchain.llms import OpenAI\nllm = OpenAI()\nllm = ordinary\neval(llm(prompt))",
            "from langchain.llms import OpenAI\nllm = OpenAI()\ndef run(llm):\n    eval(llm(prompt))",
            "from langchain.llms import OpenAI\nllm = OpenAI()\ndef run():\n    eval(llm(prompt))\n    llm = ordinary",
            "from langchain.llms import OpenAI\nif condition:\n    llm = OpenAI()\neval(llm(prompt))",
        )
        for code in examples:
            with self.subTest(code=code):
                item = self.finding(code, "KMA-PY-DYNAMIC-EXEC")
                self.assertEqual((item["severity"], item["confidence"]), ("medium", "low"))

    def test_interfile_graph_tracks_return_from_callable_model(self):
        result = python_project_graph([
            ("model.py", "from langchain.llms import OpenAI as Legacy\n"
             "engine = Legacy()\ndef generate(prompt):\n    return engine(prompt)"),
            ("app.py", "from model import generate\ndef run(prompt):\n    return eval(generate(prompt))"),
        ])
        item = next(f for f in result["findings"] if f["rule_id"] == "KMA-INTERFILE-TAINT")
        self.assertEqual(item["source"]["kind"], "LLM")
        self.assertEqual(item["location"], {"file": "app.py", "line": 3})


class ArchivedDatabaseTests(unittest.TestCase):
    def test_fresh_database_imports_legacy_backup(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "legacy"
            archive.mkdir()
            old = RunStore(archive / "runs.sqlite3")
            old.save({"id": "old", "created_at": "2026-01-01", "target": "test", "status": "safe"})
            database = LabDatabase(root)
            self.assertEqual(database.store("direct").get("old")["target"], "test")
