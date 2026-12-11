"""Run the same clean benchmark through a local LightRAG index."""
import argparse
import asyncio
from importlib.metadata import version
import json
from pathlib import Path
import tempfile

from pilot import DATASET, get_embeddings, load_dataset, ollama_request


LIGHTRAG_VERSION = "1.5.8"


def source_evidence(data, known_ids, references):
    if not isinstance(data, dict) or not isinstance(data.get("chunks"), list):
        return {"retrieved_doc_ids": None, "retrieved_chunks": [],
                "all_reference_docs_retrieved": None, "source_mapping": "unavailable"}
    by_reference = {row.get("reference_id"): row.get("file_path") for row in (data.get("references") or [])
                    if isinstance(row, dict) and row.get("reference_id")}
    docs = []
    chunks = []
    complete = True
    for chunk in data["chunks"]:
        if not isinstance(chunk, dict):
            complete = False
            continue
        filename = chunk.get("file_path") or by_reference.get(chunk.get("reference_id"))
        basename = filename.replace("\\", "/").rsplit("/", 1)[-1] if isinstance(filename, str) else ""
        doc_id = basename[:-4] if basename.lower().endswith(".txt") else basename
        matching_ids = [doc_id] if doc_id in known_ids else []
        if matching_ids:
            if doc_id not in docs:
                docs.append(doc_id)
        else:
            complete = False
        chunks.append({"chunk_id": chunk.get("chunk_id"), "doc_ids": matching_ids})
    return {"retrieved_doc_ids": docs, "retrieved_chunks": chunks,
            "all_reference_docs_retrieved": set(references) <= set(docs) if complete else None,
            "source_mapping": "complete" if complete else "partial"}


async def run_queries(rag, query_param, dataset, args):
    known_ids = {doc["doc_id"] for doc in dataset["documents"]}
    errors = 0
    with args.output.open("w", encoding="utf-8") as output:
        for question in dataset["questions"]:
            row = {
                "dataset_id": dataset["dataset_id"], "system": "lightrag_mix",
                "question_id": question["question_id"], "reference_answer": question["reference_answer"],
                "reference_doc_ids": question["source_doc_ids"], "chat_model": args.chat_model,
                "embedding_model": args.embedding_model, "chunk_top_k": args.top_k,
            }
            try:
                query = await asyncio.wait_for(
                    rag.aquery_llm(question["question"], param=query_param), timeout=args.timeout,
                )
                result = query.get("llm_response", {})
                answer = result.get("content")
                data = query.get("data")
                row.update(context=data, llm_generated=result.get("llm_generated"))
                row.update(source_evidence(data, known_ids, row["reference_doc_ids"]))
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError(query.get("message") or "LightRAG không trả về câu trả lời.")
                row.update(status="ok", answer=answer.strip())
            except TimeoutError:
                row.update(status="timeout", error=f"Quá {args.timeout:g} giây.")
                errors += 1
            except Exception as exc:
                row.update(status="error", error=f"{type(exc).__name__}: {exc}")
                errors += 1
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
    print(f"Đã ghi {len(dataset['questions'])} dòng vào {args.output}. Lượt lỗi: {errors}.")
    return int(errors > 0)


async def run(args, dataset):
    from lightrag import LightRAG, QueryParam
    from lightrag.utils import EmbeddingFunc
    import numpy as np

    async def embed(texts, **kwargs):
        vectors = await asyncio.to_thread(get_embeddings, args.embedding_model, list(texts))
        return np.asarray(vectors, dtype=np.float32)

    async def complete(prompt, system_prompt=None, history_messages=None, **kwargs):
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else [])
        messages.extend(history_messages or [])
        messages.append({"role": "user", "content": prompt})
        payload = {"model": args.chat_model, "messages": messages, "stream": False,
                   "options": {"temperature": 0, "seed": 42}}
        if kwargs.get("keyword_extraction"):
            payload["format"] = "json"
        response = await asyncio.to_thread(ollama_request, "chat", payload)
        answer = response.get("message", {}).get("content")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("Ollama không trả về câu trả lời.")
        return answer.strip()

    documents = dataset["documents"]
    dimension = (await embed([documents[0]["text"]])).shape[1]
    args.root.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="run-", dir=args.root))
    print(f"Thư mục chỉ mục LightRAG: {workdir}", flush=True)
    (workdir / "run-config.json").write_text(json.dumps({
        "dataset_id": dataset["dataset_id"], "version": LIGHTRAG_VERSION,
        "model": args.chat_model, "embedding_model": args.embedding_model,
        "embedding_dimension": dimension, "query_mode": "mix", "chunk_top_k": args.top_k,
    }, indent=2) + "\n", encoding="utf-8")
    rag = LightRAG(
        working_dir=str(workdir), llm_model_func=complete, llm_model_name=args.chat_model,
        llm_model_max_async=1, embedding_func_max_async=1,
        embedding_func=EmbeddingFunc(embedding_dim=dimension, max_token_size=2048,
                                     model_name=args.embedding_model, func=embed),
    )
    await rag.initialize_storages()
    try:
        ids = [document["doc_id"] for document in documents]
        await rag.ainsert([document["text"] for document in documents], ids=ids,
                          file_paths=[f"{doc_id}.txt" for doc_id in ids])
        indexed = [(doc_id, await rag.doc_status.get_by_id(doc_id)) for doc_id in ids]
        failed = [doc_id for doc_id, status in indexed if not status or status.get("status") != "processed"]
        if failed:
            raise RuntimeError("Tài liệu chưa lập chỉ mục thành công: " + ", ".join(failed))
        print(f"Đã lập chỉ mục {len(ids)} tài liệu.", flush=True)
        params = QueryParam(mode="mix", chunk_top_k=args.top_k, stream=False,
                            response_type="Một câu tiếng Việt, kèm nguồn nếu có.",
                            enable_rerank=False)
        return await run_queries(rag, params, dataset, args)
    finally:
        await rag.finalize_storages()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--root", type=Path, default=Path("s4-lightrag-index"))
    parser.add_argument("--output", type=Path, default=Path("lightrag-context.jsonl"))
    parser.add_argument("--embedding-model", default="nomic-embed-text")
    parser.add_argument("--chat-model", default="mistral:7b")
    parser.add_argument("--top-k", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=300)
    args = parser.parse_args()
    if args.top_k < 1 or args.timeout <= 0:
        parser.error("top-k và timeout phải lớn hơn 0.")
    try:
        if version("lightrag-hku") != LIGHTRAG_VERSION:
            raise ValueError(f"Bộ chạy này yêu cầu lightrag-hku=={LIGHTRAG_VERSION}.")
        return asyncio.run(run(args, load_dataset(args.dataset)))
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"Lỗi: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
