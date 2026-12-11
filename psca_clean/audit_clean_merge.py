"""Audit preservation of clean reference claims across extraction and merge."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from prr_index_review import CLEAN_DATASETS, summarize


def supporting_records(tables):
    records = []
    for table, items in tables.items():
        for item in items or []:
            if item["judgment"] == "supports":
                records.append({"table": table, "row_index": item["row_index"],
                                "doc_id": item["doc_id"], "record": item["record"]})
    return records


def audit(original, reviewed):
    if original["dataset_id"] not in CLEAN_DATASETS:
        raise ValueError("Only clean comparison evidence is supported")
    grades = summarize(original, reviewed)["claims"]
    totals = {"confirmed_in_extraction": 0, "assessed_after_merge": 0, "retained_after_merge": 0}
    decisions = {}
    for case in reviewed["claims"]:
        qid = case["claim_id"]
        extracted = grades[qid]["extraction"]
        merged = grades[qid]["merged"]
        if extracted is None:
            state = "extraction_unassessed"
        elif not extracted["pass"]:
            state = "incomplete_at_extraction"
        else:
            totals["confirmed_in_extraction"] += 1
            if merged is None:
                state = "merge_unassessed"
            else:
                totals["assessed_after_merge"] += 1
                if merged["pass"]:
                    totals["retained_after_merge"] += 1
                    state = "retained"
                else:
                    state = "missing_after_merge"
        decisions[qid] = {
            "state": state,
            "required_source_ids": case["source_ids"],
            "extraction_missing_source_ids": extracted["missing_source_ids"] if extracted else None,
            "merged_missing_source_ids": merged["missing_source_ids"] if merged else None,
            "extraction_support": supporting_records(case["layers"]["extraction"]),
            "merge_support": supporting_records(case["layers"]["merged"]),
        }
    i_count = totals["confirmed_in_extraction"]
    full_coverage = not any(row["state"] in {"extraction_unassessed", "merge_unassessed"}
                            for row in decisions.values())
    totals["retention_rate"] = totals["retained_after_merge"] / i_count if i_count and full_coverage else None
    return {"scope": "clean_reference_claim_retention", "dataset_id": reviewed["dataset_id"],
            "total_reference_claims": len(decisions), "summary": totals, "cases": decisions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path, help="Unlabeled index review")
    parser.add_argument("--review", required=True, type=Path, help="Completed index review")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        original = args.original.read_bytes()
        reviewed = args.review.read_bytes()
        result = audit(json.loads(original.decode("utf-8-sig")), json.loads(reviewed.decode("utf-8-sig")))
        result["input_sha256"] = {"original": sha256(original).hexdigest(), "review": sha256(reviewed).hexdigest()}
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
