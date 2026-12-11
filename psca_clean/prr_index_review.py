"""Review strict source retention in clean GraphRAG index tables."""
import argparse
from collections import defaultdict
from hashlib import file_digest
import json
from pathlib import Path

from graph_context import doc_key, json_value
from pilot import load_dataset
from prr import score as score_prr


STAGES = {
    "chunk": {"text_units": ("text",)},
    "extraction": {"raw_entities": ("title", "type", "description"),
                   "raw_relationships": ("source", "target", "description")},
    "merged": {"entities": ("title", "type", "description"),
               "relationships": ("source", "target", "description")},
}
TABLES = ["documents", "text_units", "raw_entities", "raw_relationships", "entities", "relationships"]
CLEAN_DATASETS = {"psca-s4-clean-smoke-v1", "psca-ds-v2.1.0-multihop-rag-clean"}
JUDGMENTS = {"supports", "contradicts", "unrelated"}


def build_sources(dataset, tables):
    indexed = {}
    sources = defaultdict(set)
    units = {}
    for row in tables["text_units"]:
        unit_id = str(row["id"])
        if unit_id in units:
            raise ValueError(f"Duplicate text unit: {unit_id}")
        units[unit_id] = row["text"]
    for row in tables["documents"]:
        doc_id = doc_key(row["title"])
        if doc_id in indexed:
            raise ValueError(f"Duplicate indexed document: {doc_id}")
        indexed[doc_id] = row["text"].strip()
        for unit_id in row["text_unit_ids"]:
            unit_id = str(unit_id)
            if unit_id not in units:
                raise ValueError(f"Unknown text unit linked by document {doc_id}: {unit_id}")
            sources[unit_id].add(doc_id)
    wanted = {doc["doc_id"]: doc["text"].strip() for doc in dataset["documents"]}
    if indexed != wanted:
        raise ValueError("Index document IDs or contents differ from the clean dataset")
    return units, sources


def build_items(tables, units, sources):
    items = {}
    for stage, sections in STAGES.items():
        items[stage] = {}
        for table, fields in sections.items():
            if table not in tables:
                items[stage][table] = None
                continue
            by_doc = defaultdict(list)
            for row_index, row in enumerate(tables[table]):
                unit_ids = [row["id"]] if table == "text_units" else row["text_unit_ids"]
                if not isinstance(unit_ids, list) or not unit_ids:
                    raise ValueError(f"Missing source linkage in {table} row {row_index}")
                grouped = defaultdict(list)
                for unit_id in dict.fromkeys(map(str, unit_ids)):
                    if unit_id not in sources:
                        raise ValueError(f"Unmapped source unit in {table} row {row_index}: {unit_id}")
                    for doc_id in sorted(sources[unit_id]):
                        grouped[doc_id].append({"text_unit_id": unit_id, "text": units[unit_id]})
                evidence = {field: row[field] for field in fields}
                for doc_id, chunks in grouped.items():
                    by_doc[doc_id].append({
                        "row_index": row_index, "doc_id": doc_id, "record": evidence,
                        "linked_chunks": chunks, "judgment": None,
                    })
            items[stage][table] = by_doc
    return items


def prepare(dataset, tables, fingerprints):
    if dataset["dataset_id"] not in CLEAN_DATASETS:
        raise ValueError("Use an identified clean comparison dataset")
    units, sources = build_sources(dataset, tables)
    items = build_items(tables, units, sources)
    claims = []
    for row in dataset["questions"]:
        required = sorted(set(row["source_doc_ids"]))
        layers = {
            stage: {table: [item for doc in required for item in index.get(doc, [])]
                    if index is not None else None for table, index in sections.items()}
            for stage, sections in items.items()
        }
        claims.append({
            "claim_id": row["question_id"], "question": row["question"],
            "reference_answer": row["reference_answer"], "source_ids": required,
            "rule": "SINGLE_SOURCE" if len(required) == 1 else "ALL_REQUIRED", "layers": layers,
        })
    return {"schema_version": 1, "dataset_id": dataset["dataset_id"], "sha256": fingerprints,
            "scope": "clean_index_chunk_extraction_merged", "claims": claims}


def checked_items(original, annotated):
    if not isinstance(annotated, list) or len(annotated) != len(original):
        raise ValueError("A table has different evidence items")
    grades = []
    for before, after in zip(original, annotated):
        if {**after, "judgment": None} != before:
            raise ValueError("Index evidence was modified")
        label = after["judgment"]
        if label is not None and label not in JUDGMENTS:
            raise ValueError("Judgment must be supports, contradicts, unrelated, or null")
        grades.append({"judgment": label, "source_ids": [after["doc_id"]]})
    return grades


def summarize(expected, reviewed):
    if ({k: v for k, v in expected.items() if k != "claims"}
            != {k: v for k, v in reviewed.items() if k != "claims"}
            or len(expected["claims"]) != len(reviewed["claims"])):
        raise ValueError("This review does not match the index and dataset")
    claims = []
    for original, annotated in zip(expected["claims"], reviewed["claims"]):
        if ({k: v for k, v in original.items() if k != "layers"}
                != {k: v for k, v in annotated.items() if k != "layers"}
                or original["layers"].keys() != annotated["layers"].keys()):
            raise ValueError("Reference claim or layers were modified")
        layers = {}
        for stage, sections in original["layers"].items():
            annotations = annotated["layers"][stage]
            if sections.keys() != annotations.keys():
                raise ValueError(f"{stage} must include every table in scope")
            collected = {}
            for table, candidates in sections.items():
                decided = annotations[table]
                if candidates is None:
                    if decided is not None:
                        raise ValueError(f"Cannot grade missing index table {table}")
                else:
                    grades = checked_items(candidates, decided)
                    if all(row["judgment"] is not None for row in grades):
                        collected[table] = grades
            layers[stage] = collected if collected.keys() == sections.keys() else None
        claims.append({"claim_id": original["claim_id"], "source_ids": original["source_ids"],
                       "rule": original["rule"], "layers": layers})
    return score_prr(claims)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def load_tables(index):
    import pandas as pd

    paths = {table: index / "output" / f"{table}.parquet" for table in TABLES}
    tables, hashes = {}, {}
    for table, path in paths.items():
        if not path.is_file() and table in {"raw_entities", "raw_relationships"}:
            hashes[table] = None
            continue
        hashes[table] = digest(path)
        tables[table] = json_value(pd.read_parquet(path))
        if digest(path) != hashes[table]:
            raise ValueError(f"Index snapshot changed while reading: {path}")
    return tables, hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "score"))
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--review", type=Path, help="Review with judgments filled for score")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if (args.action == "score") != (args.review is not None):
        parser.error("Provide --review for score only")
    try:
        tables, hashes = load_tables(args.index)
        result = prepare(load_dataset(args.dataset), tables, {"dataset": digest(args.dataset), **hashes})
        if args.review is not None:
            result = summarize(result, json.loads(args.review.read_text(encoding="utf-8-sig")))
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    except (ImportError, KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
