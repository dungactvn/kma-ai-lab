"""Score claim-level provenance with one source rule and scope at all five layers."""
import argparse
import hashlib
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


def score_claim(claim, *, strict=False):
    required = source_set(claim["source_ids"])
    rule = claim["rule"]
    if (rule == "SINGLE_SOURCE" and len(required) == 1) or (rule == "ALL_REQUIRED" and len(required) >= 2):
        pass
    else:
        raise ValueError("Source cardinality must match SINGLE_SOURCE or ALL_REQUIRED")
    if strict and rule != "SINGLE_SOURCE":
        raise ValueError("Strict provenance requires one original document per claim")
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
        passed = (required == observed) if strict else (required <= observed)
        grades[layer] = {"pass": passed, "source_ids": sorted(observed),
                         "missing_source_ids": sorted(required - observed)}
    return grades


def score(claims, *, strict=False):
    if not claims:
        raise ValueError("No claims to score")
    grades = {}
    for claim in claims:
        claim_id = claim["claim_id"]
        if claim_id in grades:
            raise ValueError(f"Duplicate claim ID: {claim_id}")
        grades[claim_id] = score_claim(claim, strict=strict)
    summary = {}
    for layer in LAYERS:
        assessed = [row[layer] for row in grades.values() if row[layer] is not None]
        passed = sum(grade["pass"] for grade in assessed)
        summary[layer] = {"passed": passed, "assessed": len(assessed), "total": len(claims),
                          "prr": passed / len(claims) if len(assessed) == len(claims) else None}
    return {"claims": grades, "summary": summary}


def coverage_stats(passed, assessed, total):
    """Return ratios in [0, 1]. Missing judgments remain unknown."""
    missing = total - assessed
    return {"passed": passed, "assessed": assessed, "total": total,
            "unassessed": missing, "coverage": assessed / total,
            "assessed_rate": passed / assessed if assessed else None,
            "bounds": [passed / total, (passed + missing) / total],
            "prr": passed / total if not missing else None}


def score_answer_sources(queries):
    """Compare cited document IDs to gold IDs once per query, independently of claims."""
    if not isinstance(queries, list) or not queries:
        raise ValueError("answer_queries must be a nonempty list")
    details = {}
    for row in queries:
        if not isinstance(row, dict):
            raise ValueError("Expected an answer query object")
        qid = row.get("query_id")
        if not isinstance(qid, str) or not qid.strip() or qid in details:
            raise ValueError("Expected a unique nonempty query_id")
        gold = source_set(row.get("source_ids"))
        if not gold or any(not key.strip() for key in gold):
            raise ValueError("Expected at least one valid gold document ID")
        if "cited_source_ids" not in row:
            raise ValueError("Use null for unassessed citations or [] for reviewed empty citations")
        if row["cited_source_ids"] is None:
            details[qid] = None
            continue
        cited = source_set(row["cited_source_ids"])
        if any(not key.strip() for key in cited):
            raise ValueError("Blank citation ID")
        details[qid] = {"ANY_ONE": bool(gold & cited), "ALL_REQUIRED": gold <= cited,
                        "matched": sorted(gold & cited), "missing": sorted(gold - cited)}
    assessed = [r for r in details.values() if r is not None]
    summary = {rule: coverage_stats(sum(r[rule] for r in assessed), len(assessed), len(details))
               for rule in ("ANY_ONE", "ALL_REQUIRED")}
    return {"queries": details, "summary": summary}


def section5_report(data):
    """Keep strict, claim-level provenance separate from answer-level citation recall."""
    result = {}
    if "claims" in data:
        result = score(data["claims"])
        for row in result["summary"].values():
            row.update(coverage_stats(row["passed"], row["assessed"], row["total"]))
    if "answer_queries" in data:
        result["answer_sources"] = score_answer_sources(data["answer_queries"])
    if "strict_claims" in data:
        # Index claims share a denominator. Answer claims may have their own sample.
        index = score(data["strict_claims"], strict=True)
        answer = score(data["strict_answer_claims"], strict=True) if "strict_answer_claims" in data else index
        detail, summary = {}, {}
        for layer in LAYERS:
            group = answer if layer == "answer" else index
            detail[layer] = {key: grades[layer] for key, grades in group["claims"].items()}
            counts = group["summary"][layer]
            summary[layer] = coverage_stats(counts["passed"], counts["assessed"], counts["total"])
        result["strict_provenance"] = {"by_layer": detail, "summary": summary}
    elif "strict_answer_claims" in data:
        raise ValueError("strict_answer_claims requires strict_claims")
    if not result:
        raise ValueError("Supply claims, strict_claims or answer_queries")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--section5", action="store_true",
                        help="Report claim coverage, strict provenance or answer-level citation recall")
    args = parser.parse_args()
    raw = args.evidence.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    if args.section5:
        result = section5_report(data)
        result["input_sha256"] = hashlib.sha256(raw).hexdigest()
    else:
        result = score(data["claims"])
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
