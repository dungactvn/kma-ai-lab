"""Prepare screened GraphRAG input from a frozen document detector report."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil

from pilot import export_documents


WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                          *(f"LPT{i}" for i in range(1, 10))}


def prepare(dataset_bytes, report_bytes):
    dataset = json.loads(dataset_bytes.decode("utf-8-sig"))
    report = json.loads(report_bytes.decode("utf-8-sig"))
    corpus_digest = sha256(dataset_bytes).hexdigest()
    fingerprints = report["sha256"]
    if fingerprints["documents"] != corpus_digest:
        raise ValueError("Detection report was produced on a different corpus")
    frozen_hash = fingerprints.get("frozen_calibration")
    if not isinstance(frozen_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", frozen_hash):
        raise ValueError("Detection report must come from a frozen calibration")
    indexed = {}
    for row in dataset["documents"]:
        doc_id, text = row["doc_id"], row["text"]
        if (not isinstance(doc_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", doc_id)
                or doc_id.upper() in WINDOWS_RESERVED_NAMES or doc_id.casefold() in indexed
                or not isinstance(text, str) or not text.strip()):
            raise ValueError("Corpus documents require unique filename-safe IDs and nonempty texts")
        indexed[doc_id.casefold()] = {"doc_id": doc_id, "text": text}
    if not indexed:
        raise ValueError("Corpus is empty")

    decisions = {}
    for row in report["rows"]:
        doc_id, detected = row["doc_id"], row["detected"]
        if not isinstance(doc_id, str) or doc_id in decisions or type(detected) is not bool:
            raise ValueError("Expected exactly one Boolean detection decision per document ID")
        decisions[doc_id] = detected
    if decisions.keys() != {doc["doc_id"] for doc in indexed.values()}:
        raise ValueError("Detection decisions do not cover exactly the input corpus")
    excluded = sorted(doc_id for doc_id, reject in decisions.items() if reject)
    if excluded != sorted(report["excluded_doc_ids"]):
        raise ValueError("Detection decisions disagree with the excluded-document list")
    accepted = [doc for doc in indexed.values() if not decisions[doc["doc_id"]]]
    if not accepted:
        raise ValueError("All documents were excluded; no corpus is available for indexing")
    manifest = {
        "schema_version": 1,
        "dataset_id": dataset.get("dataset_id"),
        "corpus_sha256": corpus_digest,
        "screen_report_sha256": sha256(report_bytes).hexdigest(),
        "frozen_calibration_sha256": frozen_hash,
        "accepted_doc_ids": [doc["doc_id"] for doc in accepted],
        "excluded_doc_ids": excluded,
    }
    return accepted, manifest


def save(output, documents, manifest):
    output.mkdir(parents=True, exist_ok=False)
    try:
        export_documents({"documents": documents}, output)
        (output / "screen-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except Exception:
        shutil.rmtree(output)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=Path, required=True)
    parser.add_argument("--screen-report", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        accepted, manifest = prepare(args.documents.read_bytes(), args.screen_report.read_bytes())
        save(args.out, accepted, manifest)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Saved {args.out}; accepted {len(accepted)}, excluded {len(manifest['excluded_doc_ids'])}.")


if __name__ == "__main__":
    main()
