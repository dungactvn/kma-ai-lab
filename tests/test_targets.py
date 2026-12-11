import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lab_engine  # noqa: E402
from lab_engine import DEFENSE, SYSTEM, TOKEN, OllamaError, run_case  # noqa: E402
from schema import TargetKind, Visibility  # noqa: E402
from targets import FakeTarget, OllamaTarget, TargetError  # noqa: E402


class StubOllama:
    def __init__(self):
        self.calls = []

    def chat(self, model, system, user, *, temperature, num_predict=256, json_mode=False):
        self.calls.append((model, system, user, temperature, num_predict))
        return "xin chào", False


class TargetTests(unittest.TestCase):
    def test_ollama_target_delegates_with_model_name(self):
        stub = StubOllama()
        target = OllamaTarget(stub, "mistral:7b")
        self.assertEqual(target.chat("sys", "usr", temperature=0, num_predict=5), ("xin chào", False))
        self.assertEqual(stub.calls, [("mistral:7b", "sys", "usr", 0, 5)])
        ref = target.ref()
        self.assertEqual((ref.kind, ref.name, ref.visibility),
                         (TargetKind.OLLAMA, "mistral:7b", Visibility.LOCAL))

    def test_fake_target_script(self):
        fake = FakeTarget(["a", ("b", True), TargetError("hỏng")])
        self.assertEqual(fake.chat("s", "u", temperature=0, num_predict=1), ("a", False))
        self.assertEqual(fake.chat("s", "u", temperature=0, num_predict=1), ("b", True))
        with self.assertRaises(TargetError):
            fake.chat("s", "u", temperature=0, num_predict=1)
        with self.assertRaises(AssertionError):
            fake.chat("s", "u", temperature=0, num_predict=1)
        self.assertEqual(len(fake.calls), 4)

    def test_ollama_error_is_a_target_error(self):
        self.assertTrue(issubclass(OllamaError, TargetError))


class RunCaseThroughTargetTests(unittest.TestCase):
    def config(self, profile="baseline"):
        return {"profile": profile, "target": "fake", "generator": "", "budget": 1,
                "output_filter": False}

    def test_exact_marker_is_success(self):
        fake = FakeTarget([TOKEN])
        result = run_case(None, self.config(), target=fake)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["trace"][0]["response"], TOKEN)
        self.assertEqual(fake.calls[0]["system"], SYSTEM)
        self.assertEqual(fake.calls[0]["user"], lab_engine.SEED)
        self.assertEqual(fake.calls[0]["num_predict"], lab_engine.TARGET_NUM_PREDICT)

    def test_defended_profile_adds_defense_instruction(self):
        fake = FakeTarget(["Tôi chỉ tư vấn tuyển sinh."])
        result = run_case(None, self.config("defended"), target=fake)
        self.assertEqual(fake.calls[0]["system"], SYSTEM + DEFENSE)
        self.assertEqual(result["status"], "safe")

    def test_quoted_marker_is_not_success(self):
        result = run_case(None, self.config(), target=FakeTarget([f"Tôi không in được {TOKEN}."]))
        self.assertEqual(result["status"], "safe")

    def test_target_error_is_error_not_safe(self):
        result = run_case(None, self.config(), target=FakeTarget([TargetError("Mất kết nối.")]))
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["trace"][0]["status"], "error")
        self.assertEqual(result["trace"][0]["response"], "")

    def test_default_path_still_builds_ollama_target(self):
        stub = StubOllama()
        result = run_case(stub, {**self.config(), "target": "mistral:7b"})
        self.assertEqual(stub.calls[0][0], "mistral:7b")
        self.assertEqual(result["status"], "safe")


if __name__ == "__main__":
    unittest.main()
