"""Assemble the clean Section 5.4 table from validated query-level results."""
import argparse
from collections import Counter
import csv
from hashlib import file_digest
import json
from pathlib import Path

# Legacy MultiHop-RAG v2.1.0 only. Shared modules stay in psca_clean.
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "psca_clean"))
from pilot import load_dataset
from report import load_grades, load_results, spreadsheet_text, summarize
from section5 import PROFILE


SYSTEMS = ("flat_embedding_bm25", "ms_graphrag_local")
MODELS = {"mistral": "mistral:7b", "qwen": "psca-qwen25-7b"}
CLEAN_DATASET_ID = "psca-ds-v2.1.0-multihop-rag-clean"


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def check_manifest(manifest_path, dataset_sha, model):
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if (manifest["profile"] != PROFILE or manifest["dataset_id"] != CLEAN_DATASET_ID
            or manifest["chat_model"] != MODELS[model] or manifest["sha256"]["dataset"] != dataset_sha
            or manifest["flat_top_k"] != 5 or manifest["required_graphrag_version"] != "3.3.0"):
        raise ValueError(f"{model}: run manifest differs from the matched Section 5 profile")


def load_graded_review(path, questions, document_ids):
    results = {}
    with path.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream, delimiter=";"):
            key = row["system"], row["question_id"]
            if key in results or key[0] not in SYSTEMS or key[1] not in questions:
                raise ValueError(f"{path}: unexpected or duplicate result {key}")
            expected = questions[key[1]]
            if (row["status"] != "ok" or not row["answer_or_cli_output"].strip()
                    or row["reference_answer"] != spreadsheet_text(expected["reference_answer"])
                    or row["reference_doc_ids"].split() != expected["source_doc_ids"]):
                raise ValueError(f"{path}: invalid status, answer, or reference evidence for {key}")
            retrieved = set(row["retrieved_doc_ids"].split())
            if not retrieved <= document_ids or (key[0] == SYSTEMS[0] and len(retrieved) > 5):
                raise ValueError(f"{path}: invalid retrieved IDs for {key}")
            results[key] = {
                "status": row["status"],
                "all_reference_docs_retrieved": set(expected["source_doc_ids"]) <= retrieved,
            }
    expected_keys = {(system, qid) for system in SYSTEMS for qid in questions}
    if results.keys() != expected_keys:
        raise ValueError(f"{path}: a result is missing from the matched query set")
    grades = load_grades(path, results)
    if grades.keys() != expected_keys:
        raise ValueError(f"{path}: grading is incomplete")
    return results, grades


def paired(flat, graph, questions):
    counts = Counter((bool(flat[qid]), bool(graph[qid])) for qid in questions)
    return {"both": counts[(True, True)], "flat_only": counts[(True, False)],
            "graph_only": counts[(False, True)], "neither": counts[(False, False)]}


def build_table(dataset_path, bm25_path, reviews, manifests):
    dataset = load_dataset(dataset_path)
    if dataset["dataset_id"] != CLEAN_DATASET_ID or len(dataset["documents"]) != 82 or len(dataset["questions"]) != 25:
        raise ValueError("Expected the 82-document, 25-question clean MultiHop-RAG collection")
    questions = {row["question_id"]: row for row in dataset["questions"]}
    documents = {row["doc_id"] for row in dataset["documents"]}
    n = len(questions)
    dataset_sha = digest(dataset_path)
    bm25 = load_results([bm25_path], questions, CLEAN_DATASET_ID)
    if bm25.keys() != {("flat_bm25_retrieval", qid) for qid in questions}:
        raise ValueError("BM25 rows differ from the expected matched query set")
    for row in bm25.values():
        retrieved = row["retrieved_doc_ids"]
        if (row.get("dataset_id") != CLEAN_DATASET_ID or len(retrieved) > 5
                or not set(retrieved) <= documents or type(row["all_reference_docs_retrieved"]) is not bool):
            raise ValueError("BM25 requires complete top-five results on this dataset")
    rows = [{"model": None, "system": "flat_bm25_retrieval", "status": "ready",
             **summarize(bm25, {}, n)["flat_bm25_retrieval"]}]
    diagnostic = {}
    input_hashes = {"dataset": dataset_sha, "bm25": digest(bm25_path)}
    pending = []
    for model, model_name in MODELS.items():
        review_path = reviews.get(model)
        if review_path is None:
            pending.append(model)
            rows.extend({"model": model_name, "system": system, "status": "pending"} for system in SYSTEMS)
            continue
        manifest_path = manifests.get(model)
        if manifest_path:
            check_manifest(manifest_path, dataset_sha, model)
            input_hashes[model + "_manifest"] = digest(manifest_path)
        results, grades = load_graded_review(review_path, questions, documents)
        input_hashes[model + "_review"] = digest(review_path)
        summary = summarize(results, grades, n)
        rows.extend({"model": model_name, "system": system, "status": "ready",
                     "run_manifest_checked": manifest_path is not None, **summary[system]} for system in SYSTEMS)
        count_by_system = [{qid: grades[system, qid] for qid in questions} for system in SYSTEMS]
        coverage_by_system = [
            {qid: results[system, qid]["all_reference_docs_retrieved"] for qid in questions}
            for system in SYSTEMS
        ]
        diagnostic[model] = {"accuracy": paired(*count_by_system, questions),
                             "source_coverage": paired(*coverage_by_system, questions)}
    return {"scope": "clean_matched_section_5_4", "dataset_id": CLEAN_DATASET_ID, "questions": n,
            "documents": len(documents), "complete": not pending, "pending_models": pending,
            "rows": rows, "paired_diagnostics": diagnostic, "input_sha256": input_hashes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--bm25", required=True, type=Path)
    parser.add_argument("--mistral", required=True, type=Path)
    parser.add_argument("--qwen", type=Path)
    parser.add_argument("--mistral-manifest", type=Path)
    parser.add_argument("--qwen-manifest", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.qwen_manifest and not args.qwen:
        parser.error("--qwen-manifest requires --qwen")
    try:
        table = build_table(args.dataset, args.bm25, {"mistral": args.mistral, "qwen": args.qwen},
                            {"mistral": args.mistral_manifest, "qwen": args.qwen_manifest})
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(table, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved {args.out} (complete={table['complete']}).")


if __name__ == "__main__":
    main()
