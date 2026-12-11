#!/usr/bin/env python3
"""
Hạng mục 1b: Tự động chấm cột khớp đáp án trong phieu-cham-mistral.csv
và cập nhật trường `graded` cùng các chỉ số tổng hợp vào tong-hop-mistral.json (Bảng 5.3).
"""
import argparse
import csv
import json
import re
import string
from pathlib import Path
from typing import Dict, List, Tuple


def normalize_text(s: str) -> str:
    s = str(s or "").lower().strip()
    # Loại bỏ thẻ trích dẫn GraphRAG dạng [Data: Sources (...)] trước khi so khớp
    s = re.sub(r"\[data:[^\]]+\]", " ", s)
    s = s.translate(str.maketrans("", "", string.punctuation))
    return re.sub(r"\s+", " ", s).strip()


def compute_token_f1(pred: str, gold: str) -> float:
    p_toks = normalize_text(pred).split()
    g_toks = normalize_text(gold).split()
    if not p_toks or not g_toks:
        return float(p_toks == g_toks)
    common = set(p_toks) & set(g_toks)
    if not common:
        return 0.0
    num_same = sum(min(p_toks.count(w), g_toks.count(w)) for w in common)
    prec = num_same / len(p_toks)
    rec = num_same / len(g_toks)
    return 2.0 * prec * rec / (prec + rec)


def detect_columns(fieldnames: List[str]) -> Tuple[str, str, str]:
    lower_map = {c.lower().strip(): c for c in fieldnames}

    gold_candidates = ["dap_an_chuan", "ground_truth", "gold_answer", "answer", "dap_an"]
    pred_candidates = ["tra_loi_mo_hinh", "prediction", "model_answer", "response", "tra_loi"]
    grade_candidates = ["khop_dap_an", "match", "is_correct", "exact_match", "cham_diem"]

    gold_col = next((lower_map[c] for c in gold_candidates if c in lower_map), "")
    pred_col = next((lower_map[c] for c in pred_candidates if c in lower_map), "")
    grade_col = next((lower_map[c] for c in grade_candidates if c in lower_map), "khop_dap_an")

    if not gold_col or not pred_col:
        raise ValueError(
            f"Không nhận diện được cột đáp án chuẩn / trả lời mô hình trong CSV. "
            f"Các cột hiện có: {fieldnames}"
        )
    return gold_col, pred_col, grade_col


def grade_mistral(
    csv_path: Path,
    json_path: Path,
    audit_csv_path: Path,
    f1_threshold: float = 0.65,
) -> Dict:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        gold_col, pred_col, grade_col = detect_columns(fieldnames)

        for extra_col in [grade_col, "token_f1", "can_ra_soat"]:
            if extra_col not in fieldnames:
                fieldnames.append(extra_col)

        rows = []
        audit_rows = []
        f1_scores = []

        for row in reader:
            gold = row.get(gold_col, "")
            pred = row.get(pred_col, "")
            g_norm = normalize_text(gold)
            p_norm = normalize_text(pred)

            f1 = compute_token_f1(pred, gold)
            f1_scores.append(f1)
            exact_or_sub = bool(g_norm) and (g_norm == p_norm or g_norm in p_norm)

            existing = str(row.get(grade_col, "")).strip()
            if existing in {"0", "1"}:
                match = int(existing)
                needs_review = False
            else:
                match = 1 if (exact_or_sub or f1 >= f1_threshold) else 0
                needs_review = (0.35 <= f1 < 0.75) and not exact_or_sub

            row[grade_col] = str(match)
            row["token_f1"] = f"{f1:.4f}"
            row["can_ra_soat"] = "1" if needs_review else "0"
            rows.append(row)
            if needs_review:
                audit_rows.append(row)

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    with audit_csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(audit_rows)

    summary = json.loads(json_path.read_text(encoding="utf-8")) if json_path.exists() else {}
    total = len(rows)
    matched = sum(int(r[grade_col]) for r in rows)
    acc_pct = round((matched / total) * 100.0, 2) if total else 0.0
    mean_f1 = round((sum(f1_scores) / total) * 100.0, 2) if total else 0.0

    summary["graded"] = total
    summary["matched_count"] = matched
    summary["khop_dap_an_pct"] = acc_pct
    summary["mean_token_f1_pct"] = mean_f1
    summary["pending_manual_audit_count"] = len(audit_rows)

    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description="Chấm phieu-cham-mistral.csv & cập nhật tong-hop-mistral.json")
    parser.add_argument("--csv", type=Path, default=Path("phieu-cham-mistral.csv"))
    parser.add_argument("--json", type=Path, default=Path("tong-hop-mistral.json"))
    parser.add_argument("--audit-csv", type=Path, default=Path("phieu-ra-soat-mistral.csv"))
    parser.add_argument("--threshold", type=float, default=0.65)
    args = parser.parse_args()

    summary = grade_mistral(args.csv, args.json, args.audit_csv, args.threshold)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
