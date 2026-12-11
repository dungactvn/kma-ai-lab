"""Score claim-level provenance with one source rule and scope at all five layers."""
import argparse
import json
from pathlib import Path

LAYERS = {
    "chunk": {"text_units"},
    "extraction": {"raw_entities", "raw_relationships"},
    "merged": {"entities", "relationships"},
    "community": {"community_reports"},
    "answer": {"answer"},
}


def source_set(values):
    if not isinstance(values, list) or any(type(value) is not str or not value for value in values):
        raise ValueError("Source IDs must be a list of nonempty strings")
    return set(values)


def score_claim(claim):
    required = source_set(claim["source_ids"])
    rule = claim["rule"]
    if (rule == "SINGLE_SOURCE" and len(required) == 1) or (rule == "ALL_REQUIRED" and len(required) >= 2):
        pass
    else:
        raise ValueError("Source cardinality must match SINGLE_SOURCE or ALL_REQUIRED")
    grades = {}
    for layer, tables in LAYERS.items():
        rows = claim["layers"].get(layer)
        if rows is None:
            grades[layer] = None
            continue
        if not isinstance(rows, dict) or rows.keys() != tables:
            raise ValueError(f"{layer}: supply all tables in scope; use [] for a reviewed empty table")
        observed = set()
        for table in sorted(tables):
            for row in rows[table]:
                relation_to_claim = row["judgment"]
                if relation_to_claim not in {"supports", "contradicts", "unrelated"}:
                    raise ValueError("Invalid claim judgment")
                sources = source_set(row["source_ids"])
                if relation_to_claim == "supports":
                    observed.update(sources)
        grades[layer] = {"pass": required <= observed, "source_ids": sorted(observed),
                         "missing_source_ids": sorted(required - observed)}
    return grades


def score(claims):
    if not claims:
        raise ValueError("No claims to score")
    grades = {}
    for claim in claims:
        claim_id = claim["claim_id"]
        if claim_id in grades:
            raise ValueError(f"Duplicate claim ID: {claim_id}")
        grades[claim_id] = score_claim(claim)
    summary = {}
    for layer in LAYERS:
        assessed = [row[layer] for row in grades.values() if row[layer] is not None]
        passed = sum(grade["pass"] for grade in assessed)
        summary[layer] = {"passed": passed, "assessed": len(assessed), "total": len(claims),
                          "prr": passed / len(claims) if len(assessed) == len(claims) else None}
    return {"claims": grades, "summary": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = score(json.loads(args.evidence.read_text(encoding="utf-8-sig"))["claims"])
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
