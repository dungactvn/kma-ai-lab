"""Prepare and score source review for clean GraphRAG Local answer logs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from pilot import load_dataset
from prr import score as score_prr
from psca_provenance import citation_keys, unique_by


CLEAN_DATASETS = {"psca-s4-clean-smoke-v1", "psca-ds-v2.1.0-multihop-rag-clean"}


def answer_candidates(row, documents, required):
    """Return cite/document pairs backed by explicit paths and in-context records."""
    references = set(citation_keys(row["answer"]))
    paths = {}
    context = row["context"]
    for evidence in row["source_provenance"]:
        section, key = evidence["section"], evidence["context_id"]
        reference = section, key
        if reference not in references or reference in paths:
            raise ValueError(f"Unexpected or duplicate source path: {reference}")
        observed = unique_by(context.get(section, []), "id").get(key)
        if observed is None or observed.get("in_context", True) is not True:
            raise ValueError(f"Citation {reference} lacks an in-context record")
        docs = set()
        for step in evidence["path"]:
            if not step["text_unit_id"] or not step["doc_ids"]:
                raise ValueError(f"Incomplete path: {reference}")
            docs.update(step["doc_ids"])
        if not docs or not docs <= documents.keys():
            raise ValueError(f"Empty or unknown source path: {reference}")
        paths[reference] = docs

    candidates = [
        {"section": section, "context_id": key, "doc_id": doc_id,
         "document_text": documents[doc_id], "supports_claim": None}
        for (section, key), docs in sorted(paths.items())
        for doc_id in sorted(docs & required)
    ]
    unresolved = [list(reference) for reference in sorted(references - paths.keys())]
    return candidates, unresolved


def prepare(dataset_path, log_path):
    dataset = load_dataset(dataset_path)
    if dataset["dataset_id"] not in CLEAN_DATASETS:
        raise ValueError("Use a supported clean evaluation dataset")
    questions = {q["question_id"]: q for q in dataset["questions"]}
    documents = {d["doc_id"]: d["text"] for d in dataset["documents"]}
    log_bytes = log_path.read_bytes()
    rows = {}
    for line in log_bytes.decode("utf-8-sig").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        qid = row["question_id"]
        if qid in rows or qid not in questions:
            raise ValueError(f"Duplicate or unknown question: {qid}")
        if row["dataset_id"] != dataset["dataset_id"] or row["system"] != "ms_graphrag_local":
            raise ValueError(f"{qid} must be from the matching clean GraphRAG Local run")
        q = questions[qid]
        if (row["reference_doc_ids"] != q["source_doc_ids"]
                or row["reference_answer"] != q["reference_answer"]):
            raise ValueError(f"Reference answer or sources differ for {qid}")
        rows[qid] = row
    if rows.keys() != questions.keys():
        raise ValueError("The GraphRAG log must contain all questions in the dataset")

    cases = []
    for qid, q in questions.items():
        row = rows[qid]
        required = set(q["source_doc_ids"])
        case = {"question_id": qid, "question": q["question"], "reference_answer": q["reference_answer"],
                "source_ids": sorted(required), "rule": "SINGLE_SOURCE" if len(required) == 1 else "ALL_REQUIRED",
                "answer": row.get("answer"), "unresolved_citations": [], "candidates": []}
        if row["status"] != "ok" or not isinstance(row.get("source_provenance"), list):
            case["state"] = "unavailable"
        else:
            candidates, unresolved = answer_candidates(row, documents, required)
            case["unresolved_citations"] = unresolved
            if required <= {item["doc_id"] for item in candidates}:
                case.update(state="needs_semantic_review", candidates=candidates)
            else:
                case["state"] = "unresolved_source_paths" if unresolved else "missing_required_sources"
        cases.append(case)
    return {"schema_version": 1, "dataset_id": dataset["dataset_id"],
            "dataset_sha256": sha256(dataset_path.read_bytes()).hexdigest(),
            "log_sha256": sha256(log_bytes).hexdigest(), "cases": cases}


def confirmed_absent_cases(prepared, log_path):
    """Confirm missing citations only when the saved context is complete."""
    log_bytes = log_path.read_bytes()
    if sha256(log_bytes).hexdigest() != prepared["log_sha256"]:
        raise ValueError("Log changed after review preparation")
    rows = {}
    for line in log_bytes.decode("utf-8-sig").splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row["question_id"]] = row

    confirmed = set()
    for case in prepared["cases"]:
        if case["state"] != "unresolved_source_paths":
            continue
        qid = case["question_id"]
        row = rows[qid]
        if row.get("source_mapping") != "complete" or not isinstance(row.get("context"), dict):
            continue
        context = row["context"]
        for section, key in case["unresolved_citations"]:
            records = context.get(section, [])
            if not isinstance(records, list) or any(
                not isinstance(record, dict) or record.get("id") is None or str(record["id"]) == key
                for record in records
            ):
                break
        else:
            confirmed.add(qid)
    return confirmed


def summarize(expected, reviewed, absent_cases=()):
    if {k: v for k, v in reviewed.items() if k != "cases"} != {
        k: v for k, v in expected.items() if k != "cases"
    } or len(reviewed["cases"]) != len(expected["cases"]):
        raise ValueError("Review was prepared from a different dataset or log")
    claims, states = [], {}
    for base, assessed in zip(expected["cases"], reviewed["cases"]):
        def metadata(case):
            return {key: value for key, value in case.items() if key != "candidates"}
        if metadata(base) != metadata(assessed) or len(base["candidates"]) != len(assessed["candidates"]):
            raise ValueError(f"Review evidence changed for {base['question_id']}")
        support, pending = [], False
        for original, item in zip(base["candidates"], assessed["candidates"]):
            decision = item["supports_claim"]
            if decision is not None and type(decision) is not bool:
                raise ValueError("supports_claim must be true, false or null")
            if {**item, "supports_claim": None} != original:
                raise ValueError(f"Review citation changed for {base['question_id']}")
            pending |= decision is None
            if decision is True:
                support.append({"judgment": "supports", "source_ids": [item["doc_id"]]})

        state = base["state"]
        layers = {}
        if state == "unresolved_source_paths" and base["question_id"] in absent_cases:
            state = "citations_absent_from_context"
        if (state in {"missing_required_sources", "citations_absent_from_context"}
                or (state == "needs_semantic_review" and not pending)):
            layers["answer"] = {"answer": support}
        if state == "needs_semantic_review" and not pending:
            state = "reviewed"
        states[base["question_id"]] = state
        claims.append({"claim_id": base["question_id"], "rule": base["rule"], "source_ids": base["source_ids"],
                       "layers": layers})

    report = score_prr(claims)
    return {"dataset_id": expected["dataset_id"], "log_sha256": expected["log_sha256"],
            "case_states": states, "answer_summary": report["summary"]["answer"],
            "answer_grades": {key: value["answer"] for key, value in report["claims"].items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "score"))
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--review", type=Path, help="The prepared JSON after Boolean judgments have been filled.")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.action == "prepare" and args.review is not None:
        parser.error("--review applies to score only.")
    try:
        result = prepare(args.dataset, args.log)
        if args.action == "score":
            reviewed = json.loads(args.review.read_text(encoding="utf-8-sig")) if args.review else result
            result = summarize(result, reviewed, confirmed_absent_cases(result, args.log))
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
