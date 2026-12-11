import csv, json, shutil
from pathlib import Path

base = Path(r"psca-results\section5-multihop-mistral-20261211-070058")
graded_csv = base / "phieu-cham-mistral-da-cham .csv"
clean_graded_csv = base / "phieu-cham-mistral-da-cham.csv"
target_csv = base / "phieu-cham-mistral.csv"
graded_json = base / "tong-hop-mistral-da-cham.json"
target_json = base / "tong-hop-mistral.json"

with graded_csv.open("r", encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f, delimiter=";"))

stats = {}
for r in rows:
    sys_name = r["system"].strip()
    stats.setdefault(sys_name, {"total": 0, "graded": 0, "correct": 0})
    stats[sys_name]["total"] += 1
    val = str(r.get("correct", "")).strip()
    if val in {"0", "1"}:
        stats[sys_name]["graded"] += 1
        stats[sys_name]["correct"] += int(val)

print("=== ĐỐI SOÁT 50 DÒNG TỪ PHIẾU ĐÃ CHẤM ===")
for k, v in stats.items():
    acc = round(v["correct"] / v["graded"], 4) if v["graded"] else 0
    print(f"- {k}: graded={v['graded']}/{v['total']}, correct={v['correct']}, accuracy={acc} ({acc*100:.2f}%)")

shutil.copy2(graded_csv, clean_graded_csv)
shutil.copy2(graded_csv, target_csv)
shutil.copy2(graded_json, target_json)
print("[OK] Đã đồng bộ phieu-cham-mistral.csv và tong-hop-mistral.json!")
