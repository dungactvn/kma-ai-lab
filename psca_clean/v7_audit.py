"""Offline audit helpers for Section 5 clean evaluations."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

RULE = "explicit-abstention-no-v1"
ROOT = Path(__file__).resolve().parents[1]


def revision():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, timeout=5,
                                       stderr=subprocess.DEVNULL)
    commit = dirty = None
    try:
        if Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve() == ROOT:
            commit = git("rev-parse", "HEAD").decode().strip()
            dirty = bool(git("status", "--porcelain", "--untracked-files=normal"))
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    h = hashlib.sha256()
    paths = list((ROOT / "psca_clean").glob("*.py"))
    paths += [ROOT / f for f in ("clean_web.py", "psca_clean_web.py", "model_providers.py",
                                 "lab_engine.py", "static/clean.js", "static/clean.html")]
    for p in sorted(paths):
        if p.is_file():
            h.update(p.relative_to(ROOT).as_posix().encode() + b"\0")
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return dict(commit=commit, dirty=dirty, evaluation_files_sha256=h.hexdigest())


def decision(reference, answer, raw):
    # Narrow rule for explicit refusals. A substantive negative answer is valid.
    text = " ".join(answer.casefold().split())
    if raw == 1 and reference.strip().casefold() == "no" and re.fullmatch(
        r"(?:(?:không có đủ|không đủ|thiếu) căn cứ(?: trong (?:các )?tài liệu(?: được cung cấp)?)?"
        r" để trả lời câu hỏi này(?: \([^()]*\))?|"
        r"không có tài liệu nào trong ngữ cảnh cung cấp thông tin để so sánh [^.?!]+\. "
        r"do đó, thiếu căn cứ để trả lời câu hỏi này)[.!]?", text):
        return 0, RULE
    return raw, "judge"


def review(view):
    rows = view["rows"]
    if (view.get("schema_version") != 1 or not rows or len(view["summary"]) != 1
            or len({r["question_id"] for r in rows}) != len(rows)):
        raise ValueError("Cần một báo cáo v7 không trùng câu.")
    name, stats = next(iter(view["summary"].items()))
    scores = []
    for r in rows:
        if r["system"] != name:
            raise ValueError("Sai hệ truy hồi.")
        if r.get("grade_source") == "judge":
            if r["correct"] != r["judge_correct"] or r["status"] != "ok":
                raise ValueError("Điểm gốc không nhất quán.")
            r["correct"], r["grade_source"] = decision(
                r["reference_answer"], r["answer_or_cli_output"], r["judge_correct"])
        if r.get("correct") is not None:
            scores.append(r["correct"])
    stats.update(graded=len(scores), correct=sum(scores) if scores else None,
                 accuracy_on_graded=sum(scores)/len(scores) if scores else None)
    view["review"] = dict(rule=RULE, code=revision(),
                          adjusted=[r["question_id"] for r in rows if r.get("grade_source") == RULE])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    raw = args.source.read_bytes()
    view = json.loads(raw.decode("utf-8-sig"))
    review(view)
    view["review"]["input_sha256"] = hashlib.sha256(raw).hexdigest()
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(view, f, ensure_ascii=False, indent=2)
    print("Điều chỉnh", view["review"]["adjusted"])
    print(view["summary"])


if __name__ == "__main__":
    main()
