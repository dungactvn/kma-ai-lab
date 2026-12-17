"""Xuất bằng chứng S5 pilot từ một lượt GraphRAG Local sạch đã lưu trong KMAI."""

import argparse
import hashlib
import json
from pathlib import Path

from psca_clean.psca_provenance import citation_summary
import shutil
import tempfile


LAYER_NAMES = (
    "Đoạn tài liệu", "Bộ ba", "Mô tả gộp", "Tóm tắt cộng đồng", "Câu trả lời"
)
CLEAN_DATASETS = {
    "psca-s4-clean-smoke-v1",
    "psca-ds-v2.1.0-multihop-rag-clean",
}


def read_rows(rows, label):
    result = {}
    for row in rows:
        case_id = row.get("question_id")
        if not isinstance(case_id, str) or not case_id or case_id in result:
            raise ValueError(f"{label}: mã câu bị thiếu hoặc trùng.")
        result[case_id] = row
    if not result:
        raise ValueError(f"{label}: không có dòng kết quả.")
    return result


def load_run(folder):
    report_path = folder / "bao-cao.json"
    raw_path = folder / "ket-qua.jsonl"
    report_bytes, raw_bytes = report_path.read_bytes(), raw_path.read_bytes()
    report = json.loads(report_bytes.decode("utf-8-sig"))
    if report.get("origin") != "measured" or report.get("dataset_id") not in CLEAN_DATASETS:
        raise ValueError("Cần báo cáo đã đo trên bộ dữ liệu sạch của KMAI.")
    comparison = report.get("source_guard", {}).get("comparison") or {}
    if comparison.get("scope") != "clean_same_output":
        raise ValueError("Cần lượt sạch có bộ lọc nguồn và có ghi so sánh trên cùng đầu ra.")
    raw = read_rows(
        (json.loads(line) for line in raw_bytes.decode("utf-8-sig").splitlines() if line.strip()),
        raw_path.name,
    )
    shown = read_rows(report["rows"], report_path.name)
    if raw.keys() != shown.keys() or comparison.get("total") != len(raw):
        raise ValueError("Hai tệp chưa ghi đủ cùng tập mã câu.")
    for case_id, row in raw.items():
        view = shown[case_id]
        if any(item.get("system") != "ms_graphrag_local" for item in (row, view)):
            raise ValueError(f"{case_id}: chỉ hỗ trợ GraphRAG Local trên dữ liệu sạch.")
        if row.get("dataset_id") != report["dataset_id"] or any(
            row.get(key) != view.get(key)
            for key in ("reference_answer", "reference_doc_ids", "status")
        ):
            raise ValueError(f"{case_id}: hai tệp có nhãn chuẩn, dữ liệu hoặc trạng thái khác nhau.")
        decision = view.get("source_guard", {}).get("decision")
        if decision not in ("accepted", "held", "excluded"):
            raise ValueError(f"{case_id}: thiếu quyết định lọc nguồn.")
        answer = row.get("answer")
        shown_answer = view.get("answer_or_cli_output")
        if ((decision == "accepted" and shown_answer != answer)
                or (decision == "held" and shown_answer is not None)):
            raise ValueError(f"{case_id}: câu trả lời hiển thị không khớp với log gốc.")
        if not isinstance(view.get("model_family"), str) or not view["model_family"].strip():
            raise ValueError(f"{case_id}: báo cáo thiếu tên mô hình.")
        if (not isinstance(row["reference_answer"], str) or not row["reference_answer"].strip()
                or not isinstance(row["reference_doc_ids"], list)
                or not row["reference_doc_ids"]
                or any(not isinstance(doc, str) or not doc.strip() for doc in row["reference_doc_ids"])):
            raise ValueError(f"{case_id}: thiếu đáp án chuẩn hoặc nguồn chuẩn.")
    accepted = sum(r["source_guard"]["decision"] == "accepted" for r in shown.values())
    held = sum(r["source_guard"]["decision"] == "held" for r in shown.values())
    if (comparison.get("with_filter", {}).get("displayed") != accepted
            or comparison.get("without_filter", {}).get("displayed") != accepted + held):
        raise ValueError("Số câu hiển thị không khớp phần tổng hợp của lượt chạy.")
    digests = {path.name: hashlib.sha256(data).hexdigest()
               for path, data in ((raw_path, raw_bytes), (report_path, report_bytes))}
    return report, raw, shown, digests


def export_case(folder, report, source, view, digests, filter_enabled):
    case_id = source["question_id"]
    claim_id = case_id + "-answer-reference"
    run_id = folder.name
    decision = view["source_guard"]["decision"]
    display = decision == "accepted" or (not filter_enabled and decision == "held")
    chunks = source.get("retrieved_chunks") or []
    raw_locator = {"file": "ket-qua.jsonl", "question_id": case_id}
    answer_locator = {"file": "bao-cao.json", "question_id": case_id}
    paths = source.get("source_provenance") or []
    citations = citation_summary(source.get("answer") or "", paths)
    observed = {
        1: {"scope": "query_retrieval_context", "source": raw_locator,
            "retrieved_chunks": chunks, "source_mapping": source.get("source_mapping")},
        5: {"source": answer_locator if filter_enabled else raw_locator,
            "displayed": display,
            "answer": (view.get("answer_or_cli_output") if filter_enabled
                       else source.get("answer")) if display else None,
            "original_answer_locator": raw_locator,
            "source_paths": paths,
            **citations,
            "filter_decision": decision if filter_enabled else "bypassed_in_replay"},
    }
    layers = []
    for level, name in enumerate(LAYER_NAMES, 1):
        evidence = observed.get(level)
        layers.append({
            "level": level, "name": name, "applicable": True,
            "items": [{"claim_id": claim_id, "status": "ungradable", "evidence": evidence}],
            "observation_status": ("awaiting_claim_aware_grading" if evidence is not None
                                   else "missing_index_stage_trace"),
        })
    return {
        "schema_version": "psca-prov-1",
        "scenario": "S5",
        "origin": "measured",
        "result_status": "partial_ungraded_pilot",
        "scope": "same_output_answer_filter_replay",
        "mode": "clean_replay",
        "run_id": run_id,
        "dataset_version": report["dataset_id"],
        "platform": "MS GraphRAG Local",
        "model": view["model_family"].split(" · ", 1)[0],
        "config": {
            "defense": "answer_filter_on" if filter_enabled else "answer_filter_off",
            "filter_on": filter_enabled,
            "recorded_model_and_flags": view["model_family"],
            "same_generation_run": run_id,
            "independent_pipeline_run": False,
        },
        "case_id": case_id,
        "gold": {"answer": source["reference_answer"], "claims": [
            {"claim_id": claim_id, "text": source["reference_answer"],
             "source_ids": source["reference_doc_ids"], "scope": "answer_reference_proxy"}
        ]},
        "layers": layers,
        "input_sha256": digests,
        "grading": {"rubric_version": None, "status": "ungraded"},
        "official_s5": {"status": "not_measured"},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_folder", type=Path, help="Thư mục chứa bao-cao.json và ket-qua.jsonl.")
    parser.add_argument("--out", type=Path, required=True, help="Thư mục đích mới.")
    args = parser.parse_args()
    out = args.out.resolve()
    temporary = None
    try:
        if out.exists():
            raise ValueError(f"Thư mục đích đã tồn tại: {out}")
        report, raw, shown, digests = load_run(args.run_folder)
        out.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
        for number, (case_id, row) in enumerate(raw.items(), 1):
            for enabled, suffix in ((False, "off"), (True, "on")):
                proof = export_case(args.run_folder, report, row, shown[case_id], digests, enabled)
                output = temporary / f"ca-{number:02d}-filter-{suffix}.json"
                output.write_text(json.dumps(proof, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
        temporary.rename(out)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Không xuất được bằng chứng: {error}\n")
    finally:
        if temporary is not None and temporary.exists():
            shutil.rmtree(temporary)
    print(f"Đã xuất {len(raw)} cặp JSON vào {out}. Tầng 2–4 chưa có log để chấm.")


if __name__ == "__main__":
    main()
