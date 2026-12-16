"""Read-only cross-check of original clean V7 runs against verified releases."""
import argparse
import csv
import json
from pathlib import Path

from . import check_clean_v7 as v7, report, v7_trace
from .v7_eval import SYSTEM


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_rows(view, data, raw_path, grades_path):
    cfg = view["run_config"]
    mode = cfg["mode"]
    system = SYSTEM[mode]
    require(cfg["top_k"] == (None if mode == "local" else v7.TOP_K), "Sai top_k")
    questions = {q["question_id"]: q for q in data["questions"]}
    docs = {d["doc_id"] for d in data["documents"]}
    require(len(questions) == len(data["questions"]), "Trùng mã câu chuẩn")
    expected = {(system, qid) for qid in questions}
    raw = report.load_results([raw_path], questions, data["dataset_id"])
    require(set(raw) == expected, "JSONL thiếu câu hoặc sai hệ truy hồi")
    for key, row in raw.items():
        status = row.get("status", "retrieval_only")
        require(status in ("ok", "error", "timeout", "retrieval_only"), f"Sai trạng thái {key}")
        ids = row.get("retrieved_doc_ids")
        if ids is not None:
            require(isinstance(ids, list) and all(isinstance(i, str) and i in docs for i in ids)
                    and len(ids) == len(set(ids)), f"Mã tài liệu lạ hoặc trùng {key}")
            require(mode == "local" or len(ids) <= v7.TOP_K, f"Vượt Top-K {key}")
        if mode != "local" or row.get("source_mapping") == "complete":
            require(isinstance(row.get("all_reference_docs_retrieved"), bool),
                    f"Thiếu kết quả đối chiếu nguồn {key}")
        elif row.get("all_reference_docs_retrieved") is not None:
            raise ValueError(f"Chưa đủ ánh xạ GraphRAG {key}")
    if grades_path:
        with grades_path.open(encoding="utf-8-sig", newline="") as stream:
            keys = [(r["system"], r["question_id"]) for r in csv.DictReader(stream, delimiter=";")]
        require(len(keys) == len(expected) and set(keys) == expected, "Phiếu CSV thiếu hoặc trùng câu")
    grades = report.load_grades(grades_path, raw)
    stats = report.summarize(raw, grades, len(questions))
    rebuilt = report.build_view_report(data, questions, raw, grades, stats, "measured")
    require(all(view[k] == rebuilt[k] for k in ("dataset_id", "schema_version", "origin")),
            "Sai thông tin báo cáo")
    rows = {(r["system"], r["question_id"]): r for r in view["rows"]}
    require(len(view["rows"]) == len(expected) and set(rows) == expected, "JSON thiếu hoặc trùng câu")
    for r in rebuilt["rows"]:
        key = (system, r["question_id"])
        for field, value in r.items():
            actual = rows[key][field]
            require(type(actual) is type(value) and actual == value, f"Sai {field} tại {key}")
    require(view["summary"] == stats, "Bảng tổng hợp không khớp kết quả từng câu")
    return stats[system]


def verify(path, folder):
    v7_trace.verify(path)
    info = json.loads(path.read_text(encoding="utf-8"))
    name, flow = info["dataset"], info["workflow"]
    root = path.parent
    view = json.loads((root / f"{name}-bao-cao.json").read_text(encoding="utf-8"))
    cfg = view["run_config"]
    data = v7.clean_split(v7.read_release(folder, name))
    _, version, count, digest = v7.RELEASES[name]
    require(cfg["dataset_version"] == version and cfg["split"] == "Q_clean"
            and cfg["release_file_sha256"] == digest and cfg["documents"] == count,
            "Sai phiên bản, tập dữ liệu hoặc SHA-256")
    if flow != "resume":
        clean = root / f"{name}-clean.json"
        require(cfg["clean_file_sha256"] == v7_trace.digest(clean)
                and json.loads(clean.read_text(encoding="utf-8")) == data,
                "Dữ liệu sạch không khớp bản gốc")
    if flow == "bm25":
        require(cfg["mode"] == "bm25", "Sai phương pháp BM25")
    return check_rows(view, data, root / f"{name}-ket-qua.jsonl",
                      None if flow == "bm25" else root / "phieu-cham.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Thư mục chứa hai JSON gốc")
    parser.add_argument("traces", nargs="+", type=Path)
    args = parser.parse_args()
    failed = False
    for path in args.traces:
        try:
            s = verify(path, args.folder)
            hits = s["source_hits"] if s["source_checked"] else "—"
            score = f"{s['correct']}/{s['graded']}" if s["graded"] else "chưa chấm"
            print(f"{path.name} | KHỚP | {s['recorded_rows']} câu | lỗi {s['errors']} | "
                  f"đủ nguồn {hits}/{s['source_checked']} | đáp án {score}")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error) as exc:
            print(f"{path.name} | KHÔNG XÁC MINH ĐƯỢC | {exc}")
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
