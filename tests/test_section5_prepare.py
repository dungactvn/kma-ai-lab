"""Verify that the public templates work without an index or an Ollama server."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("yaml"), "Preparation requires PyYAML")
class PrepareTests(unittest.TestCase):
    def test_clean_templates(self):
        with tempfile.TemporaryDirectory() as temp:
            for model, expected in (("mistral", "mistral:7b"), ("qwen", "psca-qwen25-7b")):
                with self.subTest(model=model):
                    out = Path(temp) / model
                    subprocess.run([
                        sys.executable, "-X", "utf8", "-B", "psca_clean/section5.py", "--prepare-only",
                        "--dataset", "psca_clean/PSCA-S4-du-lieu-mau.json",
                        "--model", model, "--out", str(out),
                    ], cwd=ROOT, check=True, capture_output=True, timeout=60)
                    manifest = json.loads((out / "section5-run.json").read_text(encoding="utf-8"))
                    self.assertEqual(manifest["status"], "prepared")
                    self.assertEqual(manifest["chat_model"], expected)
                    self.assertEqual(len(list((out / "input").glob("*.txt"))), 4)
                    self.assertIn("prompts/local_search_system_prompt.txt", manifest["sha256"])
