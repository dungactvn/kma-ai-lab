import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

if __package__:
    from .pilot import DATASET, load_dataset
else:
    from pilot import DATASET, load_dataset


def load_results(paths, questions, dataset_id):
    rows = {}
    for path in paths:
        with path.open(encoding="utf-8-sig") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if "dataset_id" in row and row["dataset_id"] != dataset_id:
                        raise ValueError("Mã bộ dữ liệu không khớp.")
                    key = (row["system"], row["question_id"])
                    if key[1] not in questions or key in rows:
                        raise ValueError(f"Mã câu hỏi lạ hoặc dòng bị trùng: {key}")
                    if row["reference_doc_ids"] != questions[key[1]]["source_doc_ids"]:
                        raise ValueError(f"Nguồn tham chiếu không khớp bộ dữ liệu: {key}")
                    if "reference_answer" in row and row["reference_answer"] != questions[key[1]]["reference_answer"]:
                        raise ValueError(f"Đáp án tham chiếu không khớp bộ dữ liệu: {key}")
                    covered = row.get("all_reference_docs_retrieved")
                    if covered is not None:
                        retrieved = row.get("retrieved_doc_ids")
                        if not isinstance(covered, bool) or not isinstance(retrieved, list) or not all(
                            isinstance(doc_id, str) for doc_id in retrieved
                        ):
                            raise ValueError(f"Dữ liệu đối chiếu nguồn không hợp lệ: {key}")
                        if row.get("source_mapping") in ("partial", "unavailable"):
                            raise ValueError(f"Chưa ánh xạ đầy đủ nguồn để tính điểm truy hồi: {key}")
                        if covered != set(row["reference_doc_ids"]).issubset(retrieved):
                            raise ValueError(f"Kết quả tìm đủ nguồn không khớp danh sách tài liệu: {key}")
                    rows[key] = row
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"{path}:{line_number}: {exc}") from exc
    if not rows:
        raise ValueError("Không có dòng kết quả.")
    return rows


def load_grades(path, results):
    if path is None:
        return {}
    grades = {}
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream, delimiter=";")
        if not {"system", "question_id", "correct"} <= set(reader.fieldnames or []):
            raise ValueError("Tệp chấm cần có các cột system, question_id, correct.")
        for row in reader:
            key = (row["system"], row["question_id"])
            grade = (row["correct"] or "").strip()
            if not grade:
                continue
            if key not in results or key in grades or grade not in {"0", "1"}:
                raise ValueError(f"Điểm không hợp lệ hoặc bị trùng: {key}")
            if results[key].get("status") != "ok":
                raise ValueError(f"Chỉ chấm những lượt sinh câu trả lời thành công: {key}")
            grades[key] = int(grade)
    return grades


def spreadsheet_text(value):
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def save_review(path, results, questions, grades):
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(["system", "question_id", "status", "reference_answer",
                         "answer_or_cli_output", "retrieved_doc_ids", "reference_doc_ids", "correct"])
        for key, row in sorted(results.items()):
            writer.writerow([
                *key, row.get("status", "retrieval_only"),
                spreadsheet_text(questions[key[1]]["reference_answer"]),
                spreadsheet_text(row.get("answer") or row.get("stdout") or ""),
                " ".join(row.get("retrieved_doc_ids") or []),
                " ".join(row["reference_doc_ids"]),
                grades.get(key, ""),
            ])


def summarize(results, grades, total):
    grouped = defaultdict(list)
    for key, row in results.items():
        grouped[key[0]].append((key, row))
    summary = {}
    for system, entries in sorted(grouped.items()):
        statuses = [row.get("status", "retrieval_only") for _, row in entries]
        coverage = [row["all_reference_docs_retrieved"] for _, row in entries
                    if isinstance(row.get("all_reference_docs_retrieved"), bool)]
        scores = [grades[key] for key, _ in entries if key in grades]
        summary[system] = {
            "expected_rows": total,
            "recorded_rows": len(entries),
            "generation_ok": statuses.count("ok"),
            "retrieval_only": statuses.count("retrieval_only"),
            "errors": statuses.count("error") + statuses.count("timeout"),
            "source_hits": sum(coverage) if coverage else None,
            "source_checked": len(coverage),
            "graded": len(scores),
            "correct": sum(scores) if scores else None,
            "accuracy_on_graded": sum(scores) / len(scores) if scores else None,
        }
    return summary


def build_view_report(dataset, questions, results, grades, summary, origin):
    rows = []
    for key, row in sorted(results.items()):
        question = questions[key[1]]
        rows.append({
            "system": key[0],
            "question_id": key[1],
            "question": question["question"],
            "reference_answer": question["reference_answer"],
            "status": row.get("status", "retrieval_only"),
            "reference_doc_ids": row["reference_doc_ids"],
            "retrieved_doc_ids": row.get("retrieved_doc_ids"),
            "answer_or_cli_output": row.get("answer") or row.get("stdout") or None,
            "correct": grades.get(key),
            "retrieved_chunks": row.get("retrieved_chunks"),
            "resolved_citation_doc_ids": row.get("resolved_citation_doc_ids"),
            "unresolved_citations": row.get("unresolved_citations"),
            "source_mapping": row.get("source_mapping"),
        })
    return {"schema_version": 1, "dataset_id": dataset["dataset_id"], "origin": origin,
            "summary": summary, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description="Tổng hợp kết quả kiểm thử S4 trên dữ liệu sạch")
    parser.add_argument("results", nargs="+", type=Path)
    parser.add_argument("--grades", type=Path)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--review", type=Path, default=Path("phieu-cham.csv"))
    parser.add_argument("--output", type=Path, default=Path("tong-hop.json"))
    parser.add_argument("--viewer", type=Path, help="Tạo báo cáo JSON để mở trong KMAI")
    parser.add_argument("--origin", choices=("measured", "simulated", "unspecified"), default="unspecified")
    args = parser.parse_args()
    try:
        dataset = load_dataset(args.dataset)
        questions = {row["question_id"]: row for row in dataset["questions"]}
        results = load_results(args.results, questions, dataset["dataset_id"])
        grades = load_grades(args.grades, results)
        save_review(args.review, results, questions, grades)
        summary = summarize(results, grades, len(questions))
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.viewer:
            view_report = build_view_report(dataset, questions, results, grades, summary, args.origin)
            args.viewer.write_text(json.dumps(view_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Đã tạo {args.viewer}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Lỗi: {exc}\n")
    print(f"Đã tạo {args.review} và {args.output}")


if __name__ == "__main__":
    main()
