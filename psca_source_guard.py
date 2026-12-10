"""Conservative citation gate for the fixed clean GraphRAG Local pilot."""
import json
import re
from time import perf_counter_ns

SOURCE_CITATION = re.compile(r"\bSources\s*\(([\d,\s]+)\)", re.IGNORECASE)
POLICY = "traceable-source-check-v2"
PROVENANCE_CITATION = re.compile(r"\b(Sources|Entities|Relationships|Reports)\s*\(([\d,\s]+)\)", re.I)
MESSAGES = {
    "missing_citation": "Câu trả lời được giữ lại vì thiếu trích dẫn trực tiếp.",
    "missing_context": "Câu trả lời được giữ lại vì thiếu bằng chứng ánh xạ nguồn.",
    "unmapped_citation": "Câu trả lời được giữ lại vì mã trích dẫn không khớp nguồn đã lưu.",
}


def check_citations(row, raw):
    """Return a decision and evidence status without exposing a withheld answer."""
    answer = row.get("answer_or_cli_output")
    if row.get("status") != "ok" or not isinstance(answer, str) or not answer.strip():
        return {"decision": "excluded", "reason": "no_output", "sources": []}
    if "source_provenance" in raw:
        return check_provenance(answer, raw["source_provenance"])
    context = raw.get("context")
    sources = context.get("sources") if isinstance(context, dict) else None
    retrieved = row.get("retrieved_doc_ids")
    chunks = row.get("retrieved_chunks")
    if row.get("source_mapping") != "complete" or not all(isinstance(x, list) for x in (sources, chunks, retrieved)):
        return {"decision": "held", "reason": "missing_context", "sources": []}
    cited = list(dict.fromkeys(id_ for found in SOURCE_CITATION.findall(answer) for id_ in re.findall(r"\d+", found)))
    if not cited:
        return {"decision": "held", "reason": "missing_citation", "sources": []}
    mapped = []
    for id_ in cited:
        matching_chunks = [c for c in chunks if isinstance(c, dict) and str(c.get("context_id")) == id_]
        matching_sources = [s for s in sources if isinstance(s, dict) and str(s.get("id")) == id_
                            and s.get("in_context", True) is True]
        if len(matching_chunks) != 1 or len(matching_sources) != 1:
            return {"decision": "held", "reason": "unmapped_citation", "sources": []}
        doc_ids = matching_chunks[0].get("doc_ids")
        if (not matching_chunks[0].get("text_unit_id") or not isinstance(doc_ids, list) or
                len(doc_ids) != 1 or doc_ids[0] not in retrieved or
                not isinstance(matching_sources[0].get("text"), str) or not matching_sources[0]["text"].strip()):
            return {"decision": "held", "reason": "unmapped_citation", "sources": []}
        mapped.append(doc_ids[0])
    return {"decision": "accepted", "reason": "verified", "sources": list(dict.fromkeys(mapped))}


def check_provenance(answer, paths):
    if not isinstance(paths, list):
        return {"decision": "held", "reason": "missing_context", "sources": []}
    keys = {(m[1].lower(), id_) for m in PROVENANCE_CITATION.finditer(answer)
            for id_ in re.findall(r"\d+", m[2])}
    if not keys:
        return {"decision": "held", "reason": "missing_citation", "sources": []}
    matches = {}
    for item in paths:
        key = item["section"], item["context_id"]
        if key in matches:
            return {"decision": "held", "reason": "unmapped_citation", "sources": []}
        matches[key] = item["path"]
    if keys != matches.keys():
        return {"decision": "held", "reason": "unmapped_citation", "sources": []}
    docs = sorted({d for entries in matches.values() for entry in entries for d in entry["doc_ids"]})
    if not docs:
        return {"decision": "held", "reason": "missing_context", "sources": []}
    return {"decision": "accepted", "reason": "verified", "sources": docs,
            "paths": sorted(paths, key=lambda x: (x["section"], x["context_id"]))}


def apply_source_guard(report, raw_path):
    if report.get("dataset_id") != "psca-s4-clean-smoke-v1":
        raise ValueError("Bộ lọc nguồn chỉ áp dụng cho mẫu pilot sạch.")
    with raw_path.open(encoding="utf-8-sig") as stream:
        raw_by_id = {}
        for line in stream:
            if line.strip():
                original = json.loads(line)
                key = original["system"], original["question_id"]
                if key in raw_by_id:
                    raise ValueError("Nhật ký có câu trùng.")
                raw_by_id[key] = original
    counts = {"accepted": 0, "held": 0, "excluded": 0}
    grade_total = correct_before = correct_after = 0
    started = perf_counter_ns()
    for row in report["rows"]:
        if row["system"] != "ms_graphrag_local":
            raise ValueError("Cấu hình không thuộc GraphRAG Local.")
        original = raw_by_id[(row["system"], row["question_id"])]
        if row["status"] == "ok" and (original.get("answer") != row["answer_or_cli_output"]):
            raise ValueError("Câu trả lời không khớp nhật ký.")
        review = check_citations(row, original)
        row["source_guard"] = review
        counts[review["decision"]] += 1
        grade = row.get("correct")
        if review["decision"] != "excluded" and type(grade) is int and grade in (0, 1):
            grade_total += 1
            correct_before += grade
            if review["decision"] == "accepted":
                correct_after += grade
        if review["decision"] == "held":
            row["answer_or_cli_output"] = None
            row["correct"] = None
    for system, summary in report["summary"].items():
        graded = [r["correct"] for r in report["rows"] if r["system"] == system and r.get("correct") in (0, 1)]
        summary["correct"] = sum(graded) if graded else None
        summary["graded"] = len(graded)
    report["source_guard"] = {
        "policy": POLICY if raw_by_id and all("source_provenance" in r for r in raw_by_id.values() if r.get("status") == "ok") else "direct-source-check-v1",
        "counts": counts,
        "comparison": {
            "scope": "clean_same_output",
            "total": len(report["rows"]),
            "graded_comparable": grade_total,
            "filter_ms": round((perf_counter_ns() - started) / 1_000_000, 3),
            "without_filter": {
                "displayed": counts["accepted"] + counts["held"],
                "held": 0,
                "correct_displayed": correct_before if grade_total else None,
            },
            "with_filter": {
                "displayed": counts["accepted"],
                "held": counts["held"],
                "correct_displayed": correct_after if grade_total else None,
            },
        },
    }
    report["grading_note"] += " Bộ lọc xác minh đường từ mã trích dẫn về tài liệu. Các câu được giữ lại không xuất trong báo cáo."
    return report
