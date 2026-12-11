"""Evaluate HippoRAG 2 retrieval on the clean pilot using the baseline's answer generator."""
import argparse
from contextlib import nullcontext
from importlib.metadata import version
from inspect import signature
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from pilot import DATASET, generate_answer, load_dataset


VERSION = "2.0.0a5"
OLLAMA = "http://127.0.0.1:11434/v1"


def extraction_field(messages):
    groups = (
        {"system"}, {"assistant"}, {"user"},
    )
    for roles in groups:
        prompt = "\n".join(
            message["content"].lower()
            for message in messages
            if message.get("role") in roles and isinstance(message.get("content"), str)
        )
        if "triples" in prompt or "triple extraction" in prompt:
            return "triples"
        if "named_entities" in prompt or "named entit" in prompt:
            return "named_entities"
    return None


def extraction_schema(field):
    item = {"type": "string"}
    if field == "triples":
        item = {"type": "array", "items": item, "minItems": 3, "maxItems": 3}
    return {
        "type": "json_schema",
        "json_schema": {
            "name": f"hipporag_{field}",
            "strict": True,
            "schema": {
                "type": "object", "properties": {field: {"type": "array", "items": item}},
                "required": [field], "additionalProperties": False,
            },
        },
    }


def constrain_ollama_openie(completions_class, model):
    original = completions_class.create

    def create(resource, *args, **kwargs):
        client = getattr(resource, "_client", None)
        base_url = str(getattr(client, "base_url", "")).rstrip("/")
        if base_url == OLLAMA and kwargs.get("model") == model:
            messages = list(kwargs.get("messages", []))
            field = extraction_field(messages)
            if field:
                kwargs["messages"] = messages
                kwargs["response_format"] = extraction_schema(field)
                kwargs.pop("stop", None)
        return original(resource, *args, **kwargs)

    return patch.object(completions_class, "create", create)


def run_queries(rag, dataset, args, answerer=generate_answer):
    by_text = {}
    for document in dataset["documents"]:
        by_text.setdefault(document["text"].strip(), []).append(document)
    failures = 0
    with args.output.open("w", encoding="utf-8") as output:
        for question in dataset["questions"]:
            row = {
                "dataset_id": dataset["dataset_id"], "system": "hipporag2",
                "question_id": question["question_id"],
                "reference_answer": question["reference_answer"],
                "reference_doc_ids": question["source_doc_ids"],
                "chat_model": args.chat_model, "embedding_model": args.embedding_model,
                "top_k": args.top_k,
            }
            try:
                solution, = rag.retrieve([question["question"]], num_to_retrieve=args.top_k)
                context, passages = [], []
                for passage, score in zip(solution.docs, solution.doc_scores, strict=True):
                    matches = by_text.get(passage.strip(), [])
                    document = matches[0] if len(matches) == 1 else None
                    doc_id = document["doc_id"] if document else None
                    numeric_score = float(score)
                    passages.append({"doc_id": doc_id, "text": passage,
                                     "score": numeric_score if math.isfinite(numeric_score) else None})
                    if document:
                        context.append(document)
                ids = list(dict.fromkeys(doc["doc_id"] for doc in context))
                complete = len(passages) == len(context)
                row.update(retrieved_doc_ids=ids, context=passages,
                           source_mapping="complete" if complete else "partial",
                           all_reference_docs_retrieved=set(question["source_doc_ids"]) <= set(ids) if complete else None)
                generation_context = [
                    {"doc_id": item["doc_id"] or f"Đoạn {i}", "text": item["text"]}
                    for i, item in enumerate(passages, 1)
                ]
                row.update(answer=answerer(args.chat_model, question["question"], generation_context), status="ok")
            except Exception as exc:
                failures += 1
                row.update(status="error", error=f"{type(exc).__name__}: {exc}")
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
    print(f"Đã ghi {len(dataset['questions'])} dòng vào {args.output}. Lượt lỗi: {failures}.")
    return int(failures > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--root", type=Path, default=Path("s4-hipporag-index"))
    parser.add_argument("--output", type=Path, default=Path("hipporag-context.jsonl"))
    parser.add_argument("--chat-model", default="mistral:7b")
    parser.add_argument("--embedding-model", default="nomic-embed-text")
    parser.add_argument("--top-k", type=int, default=2)
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("top-k phải từ 1 trở lên.")
    try:
        if version("hipporag") != VERSION:
            raise ValueError(f"Cần bản HippoRAG {VERSION} từ mã nguồn đã ghi trong README.")
        dataset = load_dataset(args.dataset)
        os.environ["OPENAI_API_KEY"] = "ollama"
        from hipporag import HippoRAG
        from hipporag.utils.config_utils import BaseConfig

        args.root.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(dir=args.root, prefix="run-")).resolve()
        print(f"Thư mục chỉ mục HippoRAG 2: {workdir}", flush=True)
        structured_openie = "qwen" in args.chat_model.casefold()
        (workdir / "run-config.json").write_text(json.dumps({
            "dataset_id": dataset["dataset_id"], "hipporag_version": VERSION,
            "chat_model": args.chat_model, "embedding_model": args.embedding_model,
            "top_k": args.top_k, "answer_generation": "shared_flat_rag_ollama",
            "openie_response_format": "json_schema" if structured_openie else "default",
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        options = BaseConfig(temperature=0)
        kwargs = {
            "global_config": options,
            "save_dir": str(workdir),
            "llm_model_name": args.chat_model,
            "embedding_model_name": args.embedding_model,
            "llm_base_url": OLLAMA,
            "embedding_base_url": OLLAMA,
        }
        if "embedding_provider" in signature(HippoRAG).parameters:
            kwargs["embedding_provider"] = "openai"
        context = nullcontext()
        if structured_openie:
            from openai.resources.chat.completions import Completions
            context = constrain_ollama_openie(Completions, args.chat_model)
            print("Dùng schema JSON cho bước OpenIE của Qwen.", flush=True)
        with context, HippoRAG(**kwargs) as rag:
            rag.index(docs=[doc["text"] for doc in dataset["documents"]])
            return run_queries(rag, dataset, args)
    except Exception as exc:
        parser.exit(1, f"Lỗi HippoRAG 2: {type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
