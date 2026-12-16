import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from psca_clean import document_anomaly as anomaly
from psca_clean import v7_audit as audit
from psca_clean.split_v7 import partition


class AuditTests(unittest.TestCase):
    def test_refusal(self):
        for answer in ("Thiếu căn cứ trong tài liệu để trả lời câu hỏi này (thiếu bài).",
                       "Không có tài liệu nào trong ngữ cảnh cung cấp thông tin để so sánh hai bài. "
                       "Do đó, thiếu căn cứ để trả lời câu hỏi này."):
            self.assertEqual(audit.decision("No", answer, 1), (0, audit.RULE))

    def test_negative_and_mixed(self):
        for answer in ("Không, hai nguồn nhất quán.",
                       "Không có sự mâu thuẫn.",
                       "Thiếu căn cứ để trả lời câu hỏi này. Tuy nhiên, kết luận là không."):
            self.assertEqual(audit.decision("no", answer, 1), (1, "judge"))

    def test_review_keeps_manual_and_original(self):
        r = dict(system="a", status="ok", correct=1, judge_correct=1, reference_answer="No",
                 answer_or_cli_output="Thiếu căn cứ để trả lời câu hỏi này.")
        view = dict(schema_version=1, summary={"a": {}}, rows=[
            dict(r, question_id="a", grade_source="judge"),
            dict(r, question_id="b", grade_source="manual")])
        audit.review(view)
        self.assertEqual(view["summary"]["a"]["accuracy_on_graded"], .5)
        self.assertEqual(view["rows"][0]["judge_correct"], 1)
        self.assertEqual(view["review"]["adjusted"], ["a"])

    def test_source_overlap_after_freeze(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            def load(i, source):
                row = dict(doc_id=i, text=i, provenance=dict(source_id=source))
                path.write_text(json.dumps(dict(documents=[row])), encoding="utf-8")
                return anomaly.read_documents(path)
            cfg = json.loads(json.dumps(anomaly.calibrate(load("a", "x"), len, .99)))
            with self.assertRaisesRegex(ValueError, "source_id"):
                anomaly.assess(cfg, load("b", "x"), len)
            with self.assertRaisesRegex(ValueError, "source_id"):
                anomaly.assess(cfg, {"b":"b"}, len)
            self.assertTrue(anomaly.assess(cfg, load("b","y"), len)["source_checked"])

    def test_order_and_overlap(self):
        rows = [dict(doc_id=str(k), text=str(k), source_id=str(k)) for k in range(5000)]
        a, b = partition(rows)
        self.assertEqual((len(a), len(b)), (2500, 2500))
        self.assertEqual((a, b), partition(rows[::-1]))
        b[0]["source_id"] = a[0]["source_id"]
        with self.assertRaisesRegex(ValueError, "source_id"):
            partition(rows)

    def test_without_git(self):
        with patch.object(audit.subprocess, "check_output", side_effect=FileNotFoundError):
            info = audit.revision()
        self.assertIsNone(info["commit"])
        self.assertIsNone(info["dirty"])
        self.assertEqual(len(info["evaluation_files_sha256"]), 64)
