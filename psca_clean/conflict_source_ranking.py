"""Rank reviewed sources for factual conflicts using Entropy-TOPSIS.

Implements the source ranking component from ConflictRAG v2 (section III-C).
Source criteria must be supplied by a separate evidence assessment.
"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path


CRITERIA = ("authority", "recency", "relevance", "specificity", "consistency")
REFERENCE = "https://arxiv.org/abs/2605.17301v2"


def entropy_weights(columns):
    information = []
    for column in columns:
        total = math.fsum(column)
        if total == 0 or len(set(column)) == 1:
            information.append(0.0)
            continue
        probabilities = [value / total for value in column if value > 0]
        entropy = -math.fsum(p * math.log(p) for p in probabilities if p > 0) / math.log(len(column))
        information.append(max(0.0, 1.0 - entropy))
    total = math.fsum(information)
    return [value / total for value in information] if total else [0.0] * len(columns)


def rank_sources(records):
    if not isinstance(records, list) or len(records) < 2:
        raise ValueError("A factual conflict requires at least two candidate sources")
    by_id = {}
    for record in records:
        doc_id = record["doc_id"]
        scores = record["scores"]
        if not isinstance(doc_id, str) or not doc_id.strip() or doc_id in by_id:
            raise ValueError("Document IDs must be unique and nonempty")
        if not isinstance(scores, dict) or scores.keys() != set(CRITERIA):
            raise ValueError("Each source must supply exactly the five credibility criteria")
        if any(type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1
               for value in scores.values()):
            raise ValueError("Credibility scores must be finite numbers in [0, 1]")
        by_id[doc_id] = scores

    doc_ids = sorted(by_id)
    columns = [[by_id[doc_id][criterion] for doc_id in doc_ids] for criterion in CRITERIA]
    weights = entropy_weights(columns)
    norms = [math.hypot(*column) for column in columns]
    normalized = [
        [weight * (by_id[doc_id][criterion] / norm) if norm else 0.0
         for criterion, weight, norm in zip(CRITERIA, weights, norms)]
        for doc_id in doc_ids
    ]
    best = [max(column) for column in zip(*normalized)]
    worst = [min(column) for column in zip(*normalized)]
    ranking = []
    for doc_id, values in zip(doc_ids, normalized):
        distance_best = math.dist(values, best)
        distance_worst = math.dist(values, worst)
        total_distance = distance_best + distance_worst
        score = distance_worst / total_distance if total_distance else 0.5
        ranking.append({"doc_id": doc_id, "closeness": score})

    ranking.sort(key=lambda record: (-record["closeness"], record["doc_id"]))
    best_score = ranking[0]["closeness"]
    tied = [entry["doc_id"] for entry in ranking
            if math.isclose(entry["closeness"], best_score, rel_tol=0.0, abs_tol=1e-12)]
    return {"weights": dict(zip(CRITERIA, weights)), "ranking": ranking, "top_doc_ids": tied,
            "preferred_doc_id": tied[0] if len(tied) == 1 else None}


def compare(cases):
    if not isinstance(cases, list) or not cases:
        raise ValueError("Provide at least one factual conflict case")
    result = {}
    for case in cases:
        qid = case["query_id"]
        if not isinstance(qid, str) or not qid.strip() or qid in result:
            raise ValueError("Query IDs must be unique and nonempty")
        result[qid] = rank_sources(case["sources"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reviewed_evidence", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        data = args.reviewed_evidence.read_bytes()
        cases = json.loads(data.decode("utf-8-sig"))["cases"]
        result = {"scope": "factual_conflict_source_ranking_only", "method": "entropy_topsis",
                  "reference": REFERENCE, "input_sha256": sha256(data).hexdigest(),
                  "criteria": CRITERIA, "vector_normalization": "euclidean",
                  "cases": compare(cases)}
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved {len(result['cases'])} rankings to {args.out}.")


if __name__ == "__main__":
    main()
