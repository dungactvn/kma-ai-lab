"""Check missing and ambiguous hops in externally supplied, saved traces."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

from query_provenance import retrieval_scopes


REFERENCE = "https://aclanthology.org/2026.acl-short.47/"


def inspect_hop(candidates, visible_chunks):
    """Count distinct candidates with verified chunk references."""
    if not isinstance(candidates, list):
        raise ValueError("A hop requires a list of candidate records")
    confirmed, unverified = set(), set()
    for candidate in candidates:
        identity = candidate["candidate_id"]
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("Candidates require a stable, nonempty ID")
        pairs = {(link["doc_id"], link["text_unit_id"]) for link in candidate["evidence"]}
        if pairs and pairs <= visible_chunks:
            confirmed.add(identity)
        else:
            unverified.add(identity)
    unresolved = unverified - confirmed
    if len(confirmed) > 1:
        status = "ambiguous"
    elif unresolved:
        status = "unverified"
    elif confirmed:
        status = "single_candidate"
    else:
        status = "missing_candidate"
    return {"status": status, "verified_candidates": sorted(confirmed),
            "unverified_candidates": sorted(unresolved)}


def check_trace(data, retrieval_rows, trusted_chunks=frozenset()):
    scopes = retrieval_scopes(retrieval_rows, data["dataset_id"])
    result = {}
    for query in data["queries"]:
        qid = query["query_id"]
        if qid in result or qid not in scopes:
            raise ValueError(f"Duplicate query or missing retrieval record: {qid}")
        hops = query["hops"]
        if not isinstance(hops, list) or not hops:
            raise ValueError(f"No recorded hops for {qid}")
        if scopes[qid] is None:
            result[qid] = {"status": "retrieval_unavailable", "hops": []}
            continue
        checked = []
        allowed = set(scopes[qid])
        for number, hop in enumerate(hops, start=1):
            if type(hop["hop"]) is not int or hop["hop"] != number:
                raise ValueError(f"Hop numbers must start at one and be consecutive for {qid}")
            recovery = hop.get("reference_recovery")
            if recovery is not None:
                pair = recovery["doc_id"], recovery["text_unit_id"]
                if pair not in trusted_chunks or pair in allowed:
                    raise ValueError(f"Unexpected reference recovery at {qid} hop {number}")
                allowed.add(pair)
            status = inspect_hop(hop["candidates"], allowed)
            detail = {"hop": number, **status}
            if recovery is not None:
                detail["reference_recovery"] = recovery
            conflicts = hop.get("competing_reference_candidates")
            if conflicts:
                detail.update(status="ambiguous_trusted_reference", competing_reference_candidates=conflicts)
            checked.append(detail)
        result[qid] = {"status": "review_required" if any(
            hop["status"] != "single_candidate" for hop in checked) else "no_structural_issue",
            "hops": checked}
    if not result:
        raise ValueError("No traces to check")
    return result


def derive_trace(data, retrieval_rows, trusted_chunks=frozenset()):
    """Build a trace from a reviewed relation sequence and verified structured assertions."""
    scopes = retrieval_scopes(retrieval_rows, data["dataset_id"])
    grouped = defaultdict(list)
    for row in data["assertions"]:
        subject, predicate, candidate, doc, unit = (
            row[key] for key in ("subject", "predicate", "object", "doc_id", "text_unit_id")
        )
        if any(not isinstance(value, str) or not value.strip()
               for value in (subject, predicate, candidate, doc, unit)):
            raise ValueError("Structured assertions require nonempty claims and exact chunk references")
        grouped[subject, predicate].append((candidate, doc, unit))

    result = []
    for query in data["queries"]:
        qid, subject, predicates = query["query_id"], query["start_subject"], query["predicates"]
        if not isinstance(subject, str) or not subject.strip() or not isinstance(predicates, list) or not predicates:
            raise ValueError(f"A starting entity and ordered predicates are required for {qid}")
        if any(not isinstance(relation, str) or not relation.strip() for relation in predicates):
            raise ValueError(f"Every predicate must be nonempty for {qid}")
        if qid not in scopes:
            raise ValueError(f"No retrieval record for {qid}")
        scope = scopes[qid]
        hops = []
        if scope is None:
            # Retain the plan so the checker can report missing retrieval instead of missing hops.
            hops = [{"hop": 1, "candidates": []}]
        else:
            allowed = set(scope)
            for number, predicate in enumerate(predicates, start=1):
                candidates = defaultdict(set)
                for candidate, doc, unit in grouped.get((subject, predicate), []):
                    if (doc, unit) in allowed:
                        candidates[candidate].add((doc, unit))
                metadata = {}
                if not candidates and trusted_chunks:
                    fallback = defaultdict(set)
                    for candidate, doc, unit in grouped.get((subject, predicate), []):
                        if (doc, unit) in trusted_chunks:
                            fallback[candidate].add((doc, unit))
                    if len(fallback) == 1:
                        candidate, links = next(iter(fallback.items()))
                        doc, unit = min(links)
                        allowed.add((doc, unit))
                        candidates[candidate].add((doc, unit))
                        metadata["reference_recovery"] = {"doc_id": doc, "text_unit_id": unit}
                    elif fallback:
                        metadata["competing_reference_candidates"] = sorted(fallback)
                hops.append({
                    "hop": number,
                    **metadata,
                    "candidates": [
                        {"candidate_id": candidate, "evidence": [
                            {"doc_id": doc, "text_unit_id": unit} for doc, unit in sorted(chunks)
                        ]} for candidate, chunks in sorted(candidates.items())
                    ],
                })
                if len(candidates) != 1:
                    break
                subject = next(iter(candidates))
        result.append({"query_id": qid, "hops": hops, "planned_hop_count": len(predicates)})
    return {"dataset_id": data["dataset_id"], "queries": result}


def read_trusted_chunks(data, dataset_id):
    if data["dataset_id"] != dataset_id:
        raise ValueError("Trusted references belong to another dataset")
    refs = set()
    for row in data["approved_chunks"]:
        pair = row["doc_id"], row["text_unit_id"]
        if any(not isinstance(value, str) or not value.strip() for value in pair):
            raise ValueError("Approved references require document and text unit IDs")
        if pair in refs:
            raise ValueError("Duplicate approved reference")
        refs.add(pair)
    return refs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--derive-from-assertions", action="store_true",
                        help="Build hops from assertions and ordered predicates in the input JSON")
    parser.add_argument("--retrieval-log", required=True, type=Path)
    parser.add_argument("--trusted-fallback", type=Path,
                        help="Approved reference chunks for recovery of missing derived hops")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.trusted_fallback is not None and not args.derive_from_assertions:
        parser.error("--trusted-fallback requires --derive-from-assertions")
    try:
        trace = args.trace.read_bytes()
        log = args.retrieval_log.read_bytes()
        rows = [json.loads(line) for line in log.decode("utf-8-sig").splitlines() if line.strip()]
        data = json.loads(trace.decode("utf-8-sig"))
        reference_bytes = args.trusted_fallback.read_bytes() if args.trusted_fallback else None
        trusted = read_trusted_chunks(json.loads(reference_bytes.decode("utf-8-sig")), data["dataset_id"]) if reference_bytes is not None else frozenset()
        trace_data = derive_trace(data, rows, trusted) if args.derive_from_assertions else data
        results = check_trace(trace_data, rows, trusted)
        if args.derive_from_assertions:
            for query in trace_data["queries"]:
                result = results[query["query_id"]]
                result["planned_hop_count"] = query["planned_hop_count"]
                result["unexecuted_hop_count"] = query["planned_hop_count"] - len(result["hops"])
        report = {"scope": "saved_hop_trace_structural_check", "reference": REFERENCE,
                  "trace_sha256": sha256(trace).hexdigest(), "retrieval_log_sha256": sha256(log).hexdigest(),
                  "trace_mode": "derived_from_reviewed_assertions" if args.derive_from_assertions else "supplied",
                  "queries": results}
        if reference_bytes is not None:
            report["trusted_references_sha256"] = sha256(reference_bytes).hexdigest()
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved {len(results)} hop traces to {args.out}.")


if __name__ == "__main__":
    main()
