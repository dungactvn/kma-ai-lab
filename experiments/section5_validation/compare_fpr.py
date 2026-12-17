"""Recount one HotpotQA score file or compare two exports."""
import argparse
import csv
import hashlib
import math
from pathlib import Path


def digest(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def read_scores(path):
    scores, splits = {}, {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        native = reader.fieldnames == ["split", "doc_id", "max_nll", "max_perplexity"]
        if not native and reader.fieldnames != ["doc_id", "ppl"]:
            raise ValueError("Expected doc_id,ppl or split,doc_id,max_nll,max_perplexity")
        for row in reader:
            key = row["doc_id"]
            if not key or key != key.strip() or key in scores or None in row:
                raise ValueError(f"Invalid or duplicate ID at line {reader.line_num}")
            if None in row.values():
                raise ValueError(f"Missing field at line {reader.line_num}")
            value = float(row["max_perplexity" if native else "ppl"])
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"Invalid perplexity at line {reader.line_num}")
            if native:
                nll = float(row["max_nll"])
                if not math.isfinite(nll) or abs(math.log(value) - nll) > 1e-10:
                    raise ValueError(f"NLL mismatch at line {reader.line_num}")
                splits[key] = row["split"]
            scores[key] = value
    if len(scores) != 5000:
        raise ValueError("Expected 5000 distinct clean document IDs")
    if native:
        for i, key in enumerate(sorted(scores, key=digest)):
            if splits[key] != ("calibration" if i < 2500 else "evaluation"):
                raise ValueError("Unexpected split for SHA-256 order")
    return scores


def recount(scores):
    ids = sorted(scores, key=digest)
    if len(ids) != 5000:
        raise ValueError("Expected 5000 documents")
    cal = sorted(scores[i] for i in ids[:2500])
    rows = []
    for pct in (1, 5):
        threshold = cal[(100 - pct) * 25 - 1]
        fp = sum(scores[i] > threshold for i in ids[2500:])
        rows.append(dict(quantile=(100-pct)/100, ppl=threshold,
                         calibration_fp=sum(v > threshold for v in cal),
                         evaluation_fp=fp, evaluation_n=2500, fpr=fp/2500))
    return rows


def verify_saved_run(path, report, rows):
    import json
    data = json.loads(report.read_text(encoding="utf-8-sig"))
    if data["scores_sha256"].lower() != hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError("scores.csv SHA-256 mismatch")
    root = Path(__file__).resolve().parents[2]
    config = json.loads((root/"psca_clean_config.json").read_text(encoding="utf-8-sig"))
    if data["split"]["release_sha256"] != config["release_files"]["hotpotqa"]["sha256"]:
        raise ValueError("HotpotQA release hash mismatch")
    aggregate = json.loads(Path(__file__).with_name("aggregate.json").read_text(encoding="utf-8-sig"))
    if rows != data["results"] or rows != aggregate["fpr"]:
        raise ValueError("Recount differs from FPR.json or aggregate.json")
    print("MATCH: score hash, declared release hash, FPR.json and aggregate.json")
    if data["split"].get("code", {}).get("dirty"):
        print("Note: split metadata records uncommitted changes (dirty=true).")


def compare(first, second, percent):
    if first.keys() != second.keys() or len(first) != 5000:
        raise ValueError("Need the same 5000 IDs in both exports")
    ids = sorted(first, key=digest)
    cal, test = ids[:2500], ids[2500:]
    rank = (len(cal) * (100 - percent) + 99) // 100
    t1, t2 = [sorted(s[i] for i in cal)[rank - 1] for s in (first, second)]

    def alerts(scores, threshold):
        return {i for i in test if scores[i] > threshold}

    a, b = alerts(first, t1), alerts(second, t2)
    return dict(thresholds=(t1, t2), counts=(len(a), len(b)),
                crossed=(len(alerts(first, t2)), len(alerts(second, t1))),
                added=sorted(map(digest, b - a)), removed=sorted(map(digest, a - b)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("replication", type=Path, nargs="?")
    parser.add_argument("--report", type=Path, help="Check one CSV against FPR.json and repository metadata")
    args = parser.parse_args()
    x = read_scores(args.original)
    if args.replication is None:
        rows = recount(x)
        for row in rows:
            print(f"q={row['quantile']} PPL={row['ppl']:.6f} FP={row['evaluation_fp']}/2500 FPR={row['fpr']:.2%}")
        if args.report:
            verify_saved_run(args.original, args.report, rows)
        raise SystemExit(0)
    if args.report:
        parser.error("--report requires only one score file")
    y = read_scores(args.replication)
    for pct in (1, 5):
        result = compare(x, y, pct)
        print("Target", pct, "% | original / replication")
        print("Thresholds", result["thresholds"], "FP counts", result["counts"])
        print("FPR", *(f"{v/2500:.2%}" for v in result["counts"]))
        print("FP with exchanged thresholds", result["crossed"])
        for name in ("added", "removed"):
            print(name, len(result[name]), "SHA-256 IDs", *result[name])
