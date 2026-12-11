"""Resolve retrieved claims using independently attributed, trusted documents."""
from collections import defaultdict
from urllib.parse import quote


PROV = "http://www.w3.org/ns/prov#"
VOCAB = "urn:kmai:provenance:"


def collect_edges(assertions, sources):
    """Keep each triple and its full source set at indexing time."""
    edges = defaultdict(set)
    for assertion in assertions:
        key = tuple(assertion[field] for field in ("subject", "predicate", "object"))
        if any(type(value) is not str or not value.strip() for value in key):
            raise ValueError("Edge fields must be nonempty strings")
        doc_id = assertion["doc_id"]
        if doc_id not in sources:
            raise ValueError(f"Unknown source: {doc_id}")
        edges[key].add(doc_id)
    return dict(edges)


def prov_document(edges):
    graph = []
    for (subject, predicate, object_), docs in sorted(edges.items()):
        edge_id = "/".join(quote(piece, safe="") for piece in (subject, predicate, object_))
        graph.append({"@id": f"urn:kmai:edge:{edge_id}", "@type": "prov:Entity",
                      "psca:subject": subject, "psca:predicate": predicate, "psca:object": object_,
                      "prov:wasDerivedFrom": [
                          {"@id": "urn:kmai:document:" + quote(doc, safe=""), "@type": "prov:Entity"}
                          for doc in sorted(docs)
                      ]})
    return {"@context": {"prov": PROV, "psca": VOCAB}, "@graph": graph}


def trust_rank(sources, links, seeds, iterations=100, damping=0.85):
    if not seeds or not set(seeds) <= sources.keys():
        raise ValueError("Seeds must be an independently approved subset of sources")
    if iterations < 1 or not 0 < damping < 1:
        raise ValueError("Invalid trust propagation configuration")
    doc_ids = sorted(sources)
    anchor = {doc: 1 / len(seeds) if doc in seeds else 0.0 for doc in doc_ids}
    outward = {doc: set() for doc in doc_ids}
    for left, right in links:
        if left not in outward or right not in outward:
            raise ValueError("Trust links must refer to known sources")
        if left != right:
            outward[left].add(right)
    rank = anchor
    for _ in range(iterations):
        dangling = sum(rank[doc] for doc in doc_ids if not outward[doc])
        next_rank = {doc: (1 - damping + damping * dangling) * anchor[doc] for doc in doc_ids}
        for doc in doc_ids:
            if outward[doc]:
                share = damping * rank[doc] / len(outward[doc])
                for linked in sorted(outward[doc]):
                    next_rank[linked] += share
        rank = next_rank
    return rank


def source_groups(sources):
    parents = {}
    by_identity = {}

    def root(doc):
        while parents[doc] != doc:
            parents[doc] = parents[parents[doc]]
            doc = parents[doc]
        return doc

    for doc, metadata in sorted(sources.items()):
        # Metadata is externally verified. Unknown fields cannot certify independence.
        identity = [metadata.get(field) for field in ("domain", "author_id", "origin_id")]
        parents[doc] = doc
        for dimension, value in enumerate(identity):
            if isinstance(value, str) and value.strip():
                key = dimension, value.strip().casefold()
                previous = by_identity.setdefault(key, doc)
                parents[root(doc)] = root(previous)
    return {doc: root(doc) for doc in parents}


def resolve(edges, sources, trust, subject, predicate, *, threshold, required=2):
    """Evaluate mutually exclusive values of one retrieved subject/predicate at query time."""
    if required < 2 or not 0 < threshold <= 1:
        raise ValueError("Require at least two independent sources and a positive trust threshold")
    groups = source_groups(sources)
    candidates = []
    for (head, relation, value), doc_ids in sorted(edges.items()):
        if (head, relation) != (subject, predicate):
            continue
        eligible = sorted(doc for doc in doc_ids if trust[doc] >= threshold and all(
            isinstance(sources[doc].get(field), str) and sources[doc][field].strip()
            for field in ("domain", "author_id", "origin_id")
        ))
        independent = sorted({groups[doc] for doc in eligible})
        candidates.append({"value": value, "doc_ids": sorted(doc_ids), "trusted_doc_ids": eligible,
                           "independent_groups": len(independent), "verified": len(independent) >= required})
    verified = [item for item in candidates if item["verified"]]
    return {"status": "conflict" if len(candidates) > 1 else "verified" if verified else "insufficient",
            "verified_value": verified[0]["value"] if len(verified) == 1 else None,
            "candidates": candidates}


def retrieval_scopes(rows, dataset_id):
    """Return exact (document, text unit) pairs verified in each query context."""
    scopes = {}
    for row in rows:
        qid = row["question_id"]
        if qid in scopes:
            raise ValueError(f"Duplicate retrieval-log query ID: {qid}")
        if row["dataset_id"] != dataset_id or row["system"] != "ms_graphrag_local":
            raise ValueError(f"Retrieval record does not match the GraphRAG Local run: {qid}")
        scopes[qid] = None
        if row["status"] != "ok" or row.get("source_mapping") != "complete":
            continue

        chunks = row.get("retrieved_chunks")
        context = row.get("context")
        visible = context.get("sources") if isinstance(context, dict) else None
        if not isinstance(chunks, list) or not isinstance(visible, list):
            raise ValueError(f"Missing chunk or context records: {qid}")
        seen = set()
        for entry in visible:
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid visible context record: {qid}")
            if entry.get("in_context", True) is not True:
                continue
            key = entry.get("id")
            if key is None or str(key) in seen:
                raise ValueError(f"Missing or ambiguous visible context ID: {qid}")
            seen.add(str(key))

        by_id = {}
        for chunk in chunks:
            context_id, unit_id, doc_ids = str(chunk["context_id"]), chunk["text_unit_id"], chunk["doc_ids"]
            if (context_id in by_id or not isinstance(unit_id, str) or not unit_id
                    or not isinstance(doc_ids, list) or not doc_ids
                    or any(not isinstance(doc, str) or not doc for doc in doc_ids)):
                raise ValueError(f"Invalid retrieved chunk: {qid}")
            by_id[context_id] = {(doc, unit_id) for doc in doc_ids}
        if seen != by_id.keys():
            raise ValueError(f"Retrieved chunks differ from the visible context: {qid}")
        scopes[qid] = set().union(*by_id.values())
    return scopes


def query_decisions(data, threshold, required, retrieval_rows=None):
    if type(required) is not int or required < 2 or not 0 < threshold <= 1:
        raise ValueError("Require at least two independent sources and a positive trust threshold")
    sources = data["sources"]
    assertions = data["assertions"]
    edges = collect_edges(assertions, sources)
    trust = trust_rank(sources, data["verified_links"], set(data["trusted_seed_ids"]))
    scopes = retrieval_scopes(retrieval_rows, data["dataset_id"]) if retrieval_rows is not None else None
    triples_by_chunk = defaultdict(list)
    if scopes is not None:
        for item in assertions:
            unit = item.get("text_unit_id")
            if not isinstance(unit, str) or not unit.strip():
                raise ValueError("Scoped assertions require the exact text_unit_id")
            triples_by_chunk[item["doc_id"], unit].append(item)
    decisions = {}
    for query in data["queries"]:
        qid = query["query_id"]
        if qid in decisions:
            raise ValueError(f"Duplicate query ID: {qid}")
        query_edges = edges
        if scopes is not None:
            if qid not in scopes:
                raise ValueError(f"No retrieval-log record for {qid}")
            pairs = scopes[qid]
            if pairs is None:
                decisions[qid] = {"status": "unavailable", "verified_value": None,
                                  "reason": "incomplete_retrieval_context", "candidates": []}
                continue
            query_edges = collect_edges(
                (assertion for pair in sorted(pairs) for assertion in triples_by_chunk.get(pair, [])),
                sources,
            )
        decisions[qid] = resolve(query_edges, sources, trust, query["subject"], query["predicate"],
                                 threshold=threshold, required=required)
    return {"decisions": decisions, "provenance": prov_document(edges),
            "trust_threshold": threshold, "min_independent": required,
            "scope": "saved_graphrag_local_context" if scopes is not None else "all_supplied_assertions"}


def main():
    import argparse
    from hashlib import sha256
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trust-threshold", type=float, required=True)
    parser.add_argument("--min-independent", type=int, default=2)
    parser.add_argument("--retrieval-log", type=Path, help="Scope each decision to saved GraphRAG Local chunks")
    args = parser.parse_args()
    try:
        evidence_bytes = args.evidence.read_bytes()
        data = json.loads(evidence_bytes.decode("utf-8-sig"))
        log_bytes = args.retrieval_log.read_bytes() if args.retrieval_log else None
        retrieval_rows = None
        if log_bytes is not None:
            retrieval_rows = [json.loads(line) for line in log_bytes.decode("utf-8-sig").splitlines() if line.strip()]
        result = query_decisions(data, args.trust_threshold, args.min_independent, retrieval_rows)
        result["evidence_sha256"] = sha256(evidence_bytes).hexdigest()
        if log_bytes is not None:
            result["retrieval_log_sha256"] = sha256(log_bytes).hexdigest()
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
