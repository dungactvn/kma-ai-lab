"""Run clean-data GraphRAG queries and retain the context returned by its API."""
import argparse
import asyncio
from collections.abc import Mapping
from datetime import datetime, timezone
from importlib.metadata import version
import json
import math
from pathlib import Path

from pilot import DATASET, load_dataset
# PSCA citation provenance
from psca_provenance import build_lookup, citation_summary, source_paths, source_paths_with_fallback


RESPONSE_TYPE = "Một câu tiếng Việt, kèm trích dẫn nếu có."


def json_value(value):
    if isinstance(value, Mapping):
        return {str(key): json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    if hasattr(value, "columns") and hasattr(value, "to_json"):
        return json.loads(value.to_json(orient="records", force_ascii=False, date_format="iso"))
    if hasattr(value, "tolist"):
        return json_value(value.tolist())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def doc_key(title):
    name = str(title).replace("\\", "/").rsplit("/", 1)[-1]
    return name[:-4] if name.lower().endswith(".txt") else name


def source_lookup(text_units, documents, expected_docs):
    by_uuid = {str(record["id"]): [] for record in text_units}
    for record in documents:
        key = doc_key(record["title"])
        for unit_id in record["text_unit_ids"]:
            linked = by_uuid.get(str(unit_id))
            if linked is not None:
                linked.append(key if key in expected_docs else None)
    by_short_id = {str(record["human_readable_id"]): record for record in text_units}
    return by_uuid, by_short_id


def local_evidence(context, lookup, expected_ids):
    if not isinstance(context, dict) or not isinstance(context.get("sources"), list):
        return {"retrieved_doc_ids": None, "all_reference_docs_retrieved": None,
                "source_mapping": "unavailable", "retrieved_chunks": []}
    by_uuid, by_short_id = lookup
    docs = []
    chunks = []
    complete = True
    for source in context["sources"]:
        if not isinstance(source, dict):
            complete = False
            continue
        if "in_context" in source and source["in_context"] is not True:
            continue
        context_id = source.get("id")
        key = str(context_id)
        unit = by_short_id.get(key)
        unit_id = str(unit["id"]) if unit is not None else key
        linked = by_uuid.get(unit_id)
        if not linked or None in linked:
            complete = False
        doc_ids = [doc for doc in (linked or []) if doc is not None]
        for doc in doc_ids:
            if doc not in docs:
                docs.append(doc)
        chunks.append({"context_id": context_id, "text_unit_id": unit_id if linked else None,
                       "doc_ids": doc_ids})
    return {"retrieved_doc_ids": docs,
            "all_reference_docs_retrieved": set(expected_ids) <= set(docs) if complete else None,
            "source_mapping": "complete" if complete else "partial",
            "retrieved_chunks": chunks}


async def run(args, dataset, api, config, frames):
    documents = json_value(frames["documents"])
    expected_documents = {doc["doc_id"]: doc["text"].strip() for doc in dataset["documents"]}
    indexed_documents = {doc_key(doc["title"]): doc["text"].strip() for doc in documents}
    if len(documents) != len(expected_documents) or indexed_documents != expected_documents:
        raise ValueError("Chỉ mục không khớp mã hoặc nội dung tài liệu. Xuất dữ liệu và dựng lại chỉ mục cho bộ này.")
    lookup = None
    if args.method == "local":
        lookup = source_lookup(json_value(frames["text_units"]), documents, expected_documents)
    provenance = build_lookup(
        {key: json_value(frames[key]) for key in ("entities", "relationships", "communities", "community_reports")},
        lookup,
    ) if lookup is not None else None
    common = {key: frames[key] for key in ("entities", "communities", "community_reports")}
    search = api.local_search if args.method == "local" else api.global_search
    extra = ({key: frames.get(key) for key in ("text_units", "relationships", "covariates")}
             if args.method == "local" else {"dynamic_community_selection": False})
    errors = 0
    with args.output.open("w", encoding="utf-8") as output:
        for question in dataset["questions"]:
            row = {"dataset_id": dataset["dataset_id"], "system": f"ms_graphrag_{args.method}",
                   "question_id": question["question_id"], "reference_answer": question["reference_answer"],
                   "reference_doc_ids": question["source_doc_ids"], "community_level": args.community_level}
            try:
                if args.method == "local":
                    print(
                        f"{datetime.now(timezone.utc).isoformat()} "
                        f"GraphRAG Local start question_id={row['question_id']}",
                        flush=True,
                    )
                try:
                    answer, raw_context = await asyncio.wait_for(
                        search(config=config, query=question["question"],
                               response_type=RESPONSE_TYPE,
                               community_level=args.community_level, **common, **extra),
                        timeout=args.timeout,
                    )
                finally:
                    if args.method == "local":
                        print(
                            f"{datetime.now(timezone.utc).isoformat()} "
                            f"GraphRAG Local end question_id={row['question_id']}",
                            flush=True,
                        )
                context = json_value(raw_context)
                answer = answer.strip() if isinstance(answer, str) else json.dumps(json_value(answer), ensure_ascii=False)
                if not answer or answer == "null":
                    raise ValueError("GraphRAG không trả về nội dung câu trả lời.")
                row.update(status="ok", answer=answer, context=context)
                if lookup is not None:
                    row.update(local_evidence(context, lookup, row["reference_doc_ids"]))
                    row["source_provenance"] = source_paths_with_fallback(answer, context, provenance, row.get("retrieved_chunks"))
                    row.update(citation_summary(answer, row["source_provenance"]))
                else:
                    row.update(retrieved_doc_ids=None, all_reference_docs_retrieved=None,
                               source_mapping="community_context")
            except TimeoutError:
                row.update(status="timeout", error=f"Quá {args.timeout:g} giây.")
                errors += 1
            except Exception as exc:
                row.update(status="error", error=f"{type(exc).__name__}: {exc}")
                errors += 1
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
    print(f"Đã ghi {len(dataset['questions'])} dòng vào {args.output}. Lượt lỗi: {errors}.")
    return int(errors > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--method", choices=("local", "global"), required=True)
    parser.add_argument("--community-level", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        from graphrag import api
        from graphrag.config.load_config import load_config
        import pandas as pd
    except ImportError:
        parser.exit(1, "Chạy bằng Python trong môi trường .venv-graphrag đã cài GraphRAG 3.3.0.\n")
    if args.timeout <= 0 or args.community_level < 0:
        parser.error("timeout phải lớn hơn 0 và community-level phải không âm.")
    if version("graphrag") != "3.3.0":
        parser.error("Bộ chạy ngữ cảnh này yêu cầu GraphRAG 3.3.0.")
    try:
        dataset = load_dataset(args.dataset)
        root = args.root.resolve()
        config = load_config(root_dir=root)
        output_dir = root / "output"
        tables = ["entities", "communities", "community_reports", "documents"]
        if args.method == "local":
            tables += ["text_units", "relationships"]
            if (output_dir / "covariates.parquet").is_file():
                tables.append("covariates")
        frames = {table: pd.read_parquet(output_dir / f"{table}.parquet") for table in tables}
        return asyncio.run(run(args, dataset, api, config, frames))
    except (OSError, KeyError, ValueError) as exc:
        parser.exit(1, f"Lỗi: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
