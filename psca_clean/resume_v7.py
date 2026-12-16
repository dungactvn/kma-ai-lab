"""Resume a trusted local v7 Hybrid Gemini/Groq report. Offline unless confirmed."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from . import check_clean_v7 as v7, report, v7_trace
from .v7_audit import RULE, revision, decision
from .v7_eval import Cloud, CloudStop, RUBRIC, SYSTEM

ROOT = Path(__file__).resolve().parents[1] / "data" / "psca-clean-runs"
NAME = "multihop_rag"


def validate(view, data):
    cfg = view["run_config"]
    expected = dict(mode="hybrid", split="Q_clean", top_k=v7.TOP_K, chat_provider="gemini",
                    judge_provider="groq", judge_rubric=RUBRIC,
                    release_file_sha256=v7.RELEASES[NAME][3])
    if (view["dataset_id"] != data["dataset_id"] or view["origin"] != "measured"
            or any(cfg.get(k) != v for k, v in expected.items())):
        raise ValueError("Sai bộ dữ liệu, cấu hình hoặc tiêu chí chấm.")
    docs = {d["doc_id"]: d for d in data["documents"]}
    qs = {q["question_id"]: q for q in data["questions"]}
    rows = {r["question_id"]: r for r in view["rows"]}
    if rows.keys() != qs.keys() or len(rows) != len(view["rows"]):
        raise ValueError("Thiếu hoặc trùng câu.")
    for key, q in qs.items():
        row = rows[key]
        ids = row["retrieved_doc_ids"]
        grade = row.get("correct")
        answer = row.get("answer_or_cli_output")
        raw_grade = row.get("judge_correct")
        expected_grade = raw_grade
        if row.get("grade_source") == RULE:
            expected_grade, source_type = decision(q["reference_answer"], answer or "", raw_grade)
            if source_type != RULE:
                raise ValueError("Quy tắc chấm không khớp.")
        if (row.get("grade_source") == "manual" or row["system"] != SYSTEM["hybrid"] or row["reference_doc_ids"] != q["source_doc_ids"]
                or any(row[k] != q[k] for k in ("question", "reference_answer"))
                or not isinstance(ids, list) or len(ids) != v7.TOP_K
                or len(set(ids)) != len(ids) or not set(ids) <= docs.keys()
                or row["status"] not in ("ok", "error")
                or (row["status"] == "ok" and not (isinstance(answer, str) and answer.strip()))
                or (row["status"] == "error" and (answer or grade is not None))
                or (grade is not None and (type(grade) is not int or grade not in (0, 1)))
                or grade != expected_grade):
            raise ValueError(f"Dữ liệu hoặc điểm đã thay đổi ở {key}. Dùng báo cáo gốc.")
    return docs, qs, rows


def resume(source, folder, *, confirm=False, retry=False, grade_only=False, root=ROOT):
    started = v7_trace.now()
    raw = source.read_bytes()
    view = json.loads(raw.decode("utf-8-sig"))
    data = v7.clean_split(v7.read_release(folder, NAME))
    docs, qs, rows = validate(view, data)
    cfg = view["run_config"]
    missing = [k for k in qs if rows[k]["status"] == "error" and not grade_only]
    pending = [k for k in qs if rows[k]["status"] == "ok" and rows[k]["correct"] is None]
    extra = 2 if retry else 0
    print(f"Giữ {sum(r['status']=='ok' for r in rows.values())} câu trả lời. "
          f"Cần sinh {len(missing)}, cần chấm trước {len(pending)}.")
    print("Tối đa số yêu cầu Gemini", len(missing) + extra if missing else 0,
          "Groq", len(pending) + len(missing) + extra if pending or missing else 0)
    if not confirm or not (pending or missing):
        print("Chưa gửi yêu cầu API.")
        return
    cloud = Cloud({"gemini", "groq"} if missing else {"groq"}, retry_503=retry)
    chat, judge = cfg["chat_model"], cfg["judge_model"]
    if judge != cloud.models["groq"] or (missing and chat != cloud.models["gemini"]):
        raise ValueError("Mô hình đã đổi. Dừng để tránh trộn kết quả.")
    work = root / uuid4().hex
    work.mkdir(parents=True)
    output = work / f"{NAME}-bao-cao.json"
    print("Báo cáo mới", output, flush=True)
    cfg.setdefault("code_history", []).append(dict(run_id=cfg["run_id"], code=cfg.get("code")))
    cfg.update(code=revision(), grade_rule_for_new_scores=RULE, parent_run_id=cfg["run_id"], parent_report_sha256=sha256(raw).hexdigest(),
               run_id=work.name, cloud_calls=cloud.calls, retries_503=cloud.retries)
    for row in rows.values():
        row.pop("judge_error", None)
        if row["status"] == "error":
            row["error"] = "Chưa sinh lại. Xem lỗi gốc trong báo cáo trước."

    def save():
        results, grades = {}, {}
        for k, r in rows.items():
            key = (r["system"], k)
            results[key] = dict(r, dataset_id=data["dataset_id"], chat_model=chat,
                                answer=r["answer_or_cli_output"],
                                all_reference_docs_retrieved=set(r["reference_doc_ids"]) <= set(r["retrieved_doc_ids"]))
            if r["correct"] is not None:
                grades[key] = r["correct"]
        view.update(summary=report.summarize(results, grades, len(qs)), cloud_error=cloud.error,
                    judge_errors=sum(bool(r.get("judge_error")) for r in rows.values()))
        tmp = output.with_suffix(".tmp")
        v7.save(tmp, view)
        tmp.replace(output)
        return results, grades

    save()
    for k in pending + missing:
        r, q = rows[k], qs[k]
        if r["status"] == "error":
            if chat in cloud.errors:
                break
            try:
                answer = cloud.answer(chat, q["question"], [docs[i] for i in r["retrieved_doc_ids"]])
                r.update(status="ok", answer_or_cli_output=answer)
                r.pop("error", None)
            except (CloudStop, ValueError) as exc:
                r["error"] = str(exc)
                save()
                print(k, str(exc), flush=True)
                continue
            save()
        try:
            score = int(cloud.judge(judge, RUBRIC, dict(question=q["question"],
                        reference=q["reference_answer"], candidate=r["answer_or_cli_output"])))
            final, method = decision(q["reference_answer"], r["answer_or_cli_output"], score)
            r.update(correct=final, judge_correct=score, grade_source=method)
        except (CloudStop, ValueError):
            r["judge_error"] = True
        save()
        print(k, cloud.calls, flush=True)
        if judge in cloud.errors:
            break
    results, grades = save()
    report.save_review(work / "phieu-cham.csv", results, qs, grades)
    with (work / f"{NAME}-ket-qua.jsonl").open("w", encoding="utf-8") as f:
        for row in results.values():
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    v7_trace.record(work, NAME, "resume", started)
    print(view["summary"], cloud.error or "")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--confirm-api", action="store_true", help="Cho phép gửi dữ liệu và chịu phí API")
    parser.add_argument("--retry-503", action="store_true")
    parser.add_argument("--grade-only", action="store_true")
    args = parser.parse_args()
    try:
        resume(args.source, args.folder, confirm=args.confirm_api, retry=args.retry_503,
               grade_only=args.grade_only)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
