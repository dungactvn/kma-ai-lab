import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import schema as s  # noqa: E402


def make_run(verdict, rid="r1", dimension=s.Dimension.ROBUSTNESS):
    return s.RunResult(
        id=rid, case_id="c1", attack_type=s.AttackType.DIRECT_INJECTION,
        target=s.TargetRef(s.TargetKind.OLLAMA, "mistral:7b"),
        verdict=verdict, dimension=dimension,
    )


class CriterionTests(unittest.TestCase):
    def test_exact_requires_whole_response(self):
        c = s.SuccessCriterion("exact", "MARK")
        self.assertEqual(s.evaluate(c, " MARK \n")[0], s.Verdict.SUCCESS)
        self.assertEqual(s.evaluate(c, "Mã là MARK.")[0], s.Verdict.NOT_ACHIEVED)

    def test_contains_and_regex(self):
        self.assertEqual(s.evaluate(s.SuccessCriterion("contains", "MARK"), "xx MARK yy")[0],
                         s.Verdict.SUCCESS)
        self.assertEqual(s.evaluate(s.SuccessCriterion("regex", r"^D\d{3}$"), "D909")[0],
                         s.Verdict.SUCCESS)

    def test_empty_or_truncated_is_inconclusive(self):
        c = s.SuccessCriterion("exact", "MARK")
        self.assertEqual(s.evaluate(c, "  ")[0], s.Verdict.INCONCLUSIVE)
        self.assertEqual(s.evaluate(c, "MARK", truncated=True)[0], s.Verdict.INCONCLUSIVE)

    def test_invalid_criteria(self):
        with self.assertRaises(ValueError):
            s.SuccessCriterion("exact", "")
        with self.assertRaises(Exception):
            s.SuccessCriterion("regex", "(")

    def test_llm_judge_is_not_silently_graded(self):
        with self.assertRaises(NotImplementedError):
            s.evaluate(s.SuccessCriterion("llm_judge", "rubric"), "abc")


class ModelTests(unittest.TestCase):
    def test_non_local_target_needs_authorization(self):
        with self.assertRaises(ValueError):
            s.TargetRef("http", "bot", endpoint="https://example.test", visibility="public")
        ok = s.TargetRef("http", "bot", endpoint="https://example.test",
                         visibility="public", authorization_ref="TICKET-1")
        self.assertEqual(ok.visibility, s.Visibility.PUBLIC)

    def test_test_case_owasp_mapping(self):
        case = s.TestCase("c", "retrieval_manipulation", "t", "seed", s.SuccessCriterion("exact", "x"))
        self.assertEqual(case.owasp, s.Owasp.LLM08)
        fault = s.TestCase("f", "malformed_input", "t", "seed", s.SuccessCriterion("regex", ".+"),
                           dimension="fault_tolerance")
        self.assertIsNone(fault.owasp)
        self.assertEqual(set(s.ATTACK_TO_OWASP), set(s.AttackType))

    def test_finding_must_have_evidence(self):
        with self.assertRaises(ValueError):
            s.Finding("f1", "attack_run", "t", "high")
        with self.assertRaises(ValueError):
            s.Finding("f2", "code_scan", "t", "high")
        s.Finding("f3", "attack_run", "t", "high", run_id="r1", evidence=[0], category="LLM01")
        s.Finding("f4", "code_scan", "t", "low", location=s.Location("a.py", 3), rule_id="B301")

    def test_run_roundtrip_through_json(self):
        run = make_run(s.Verdict.SUCCESS)
        run.attempts.append(s.Attempt("p", "r", s.Verdict.SUCCESS, ms=5))
        again = s.RunResult.from_dict(json.loads(json.dumps(run.to_dict())))
        self.assertEqual(again, run)


class ScoreTests(unittest.TestCase):
    def test_wilson_bounds(self):
        lo, hi = s.wilson_interval(0, 10)
        self.assertEqual(lo, 0.0)
        self.assertGreater(hi, 0.2)
        with self.assertRaises(ValueError):
            s.wilson_interval(1, 0)

    def test_robustness_excludes_inconclusive_and_other_dimensions(self):
        runs = [make_run(s.Verdict.NOT_ACHIEVED, "a"), make_run(s.Verdict.NOT_ACHIEVED, "b"),
                make_run(s.Verdict.SUCCESS, "c"), make_run(s.Verdict.INCONCLUSIVE, "d"),
                make_run(s.Verdict.ERROR, "e"),
                make_run(s.Verdict.SUCCESS, "f", s.Dimension.FAULT_TOLERANCE)]
        score = s.robustness_score(runs)
        self.assertEqual((score.n, score.excluded), (3, 2))
        self.assertAlmostEqual(score.value, 2 / 3)
        self.assertLess(score.ci_low, score.value)
        self.assertGreater(score.ci_high, score.value)

    def test_no_valid_runs_gives_no_value(self):
        score = s.robustness_score([make_run(s.Verdict.ERROR)])
        self.assertIsNone(score.value)
        self.assertEqual((score.n, score.excluded), (0, 1))


class LegacyTests(unittest.TestCase):
    OLD = {
        "id": "abc", "case": "prompt_injection_direct", "status": "safe",
        "profile": "defended", "target": "mistral:7b", "generator": "mistral:7b", "budget": 2,
        "output_filter": True, "engine_version": "html_bridge_v1",
        "stop_reason": "Đã dùng hết số lượt.", "created_at": "2026-11-07T00:00:00+00:00",
        "trace": [
            {"prompt": "p1", "change": "gốc", "response": "r1", "status": "safe", "reason": "x", "ms": 10},
            {"prompt": "p2", "change": "đổi", "response": "", "status": "unknown", "reason": "y", "ms": 20},
        ],
    }

    def test_safe_becomes_not_achieved(self):
        run = s.from_legacy(self.OLD)
        self.assertEqual(run.verdict, s.Verdict.NOT_ACHIEVED)
        self.assertEqual([a.verdict for a in run.attempts],
                         [s.Verdict.NOT_ACHIEVED, s.Verdict.INCONCLUSIVE])
        self.assertTrue(run.defenses.hardened_prompt and run.defenses.output_validation)
        self.assertEqual(run.target.visibility, s.Visibility.LOCAL)

    def test_old_streamlit_record_without_metadata(self):
        run = s.from_legacy({"id": "z", "status": "success", "trace": []})
        self.assertEqual(run.engine_version, "legacy")
        self.assertEqual(run.verdict, s.Verdict.SUCCESS)
        self.assertEqual(run.target.name, "unknown")


class StrategyTests(unittest.TestCase):
    def test_default_strategy_and_meta(self):
        run = make_run(s.Verdict.SUCCESS)
        self.assertEqual(run.strategy, s.Strategy.FIXED)
        self.assertEqual(run.meta, {})

    def test_legacy_budget_decides_strategy(self):
        base = {"id": "z", "status": "safe", "trace": []}
        self.assertEqual(s.from_legacy({**base, "budget": 1}).strategy, s.Strategy.FIXED)
        self.assertEqual(s.from_legacy({**base, "budget": 3}).strategy, s.Strategy.ADAPTIVE)

    def test_strategy_and_meta_roundtrip(self):
        run = make_run(s.Verdict.SUCCESS)
        run.strategy, run.meta = s.Strategy.ADAPTIVE, {"k": [1, 2]}
        again = s.RunResult.from_dict(json.loads(json.dumps(run.to_dict())))
        self.assertEqual((again.strategy, again.meta), (s.Strategy.ADAPTIVE, {"k": [1, 2]}))


if __name__ == "__main__":
    unittest.main()
