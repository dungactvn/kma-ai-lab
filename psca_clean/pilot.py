import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DATASET = Path(__file__).with_name("PSCA-S4-du-lieu-mau.json")



def load_dataset(path):
    dataset = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(dataset, dict) or not isinstance(dataset.get("dataset_id"), str) or not dataset["dataset_id"].strip():
        raise ValueError("Bộ dữ liệu phải có dataset_id.")
    ids = {}
    required = {
        "documents": ("doc_id", "source", "text"),
        "questions": ("question_id", "question", "reference_answer"),
    }
    for section, fields in required.items():
        rows = dataset.get(section)
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Bộ dữ liệu cần ít nhất một dòng trong {section}.")
        section_ids = set()
        for row in rows:
            if not isinstance(row, dict) or any(
                not isinstance(row.get(field), str) or not row[field].strip() for field in fields
            ):
                raise ValueError(f"Dòng trong {section} thiếu trường văn bản bắt buộc.")
            row_id = row[fields[0]]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", row_id) or row_id in section_ids:
                raise ValueError(f"Mã trùng hoặc không hợp lệ: {row_id}")
            section_ids.add(row_id)
        ids[section] = section_ids
    for question in dataset["questions"]:
        sources = question.get("source_doc_ids")
        if not isinstance(sources, list) or not sources or any(
            not isinstance(doc, str) or doc not in ids["documents"] for doc in sources
        ):
            raise ValueError(f"Nguồn tham chiếu không hợp lệ: {question['question_id']}")
    return dataset


def tokenize(value):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", value).casefold())


def bm25_retriever(documents):
    """Build corpus statistics once per run, keeping the original scoring and tie order."""
    frequencies = [Counter(tokenize(doc["text"])) for doc in documents]
    lengths = [sum(counts.values()) for counts in frequencies]
    average_length = sum(lengths) / len(lengths) or 1
    document_counts = Counter(term for counts in frequencies for term in counts)

    def rank(question, top_k=None):
        query_terms = sorted(set(tokenize(question)))
        ranked = []
        for document, counts, length in zip(documents, frequencies, lengths):
            score = 0.0
            for term in query_terms:
                frequency = counts[term]
                if frequency:
                    df = document_counts[term]
                    idf = math.log1p((len(documents) - df + 0.5) / (df + 0.5))
                    normalization = 1.2 * (0.25 + 0.75 * length / average_length)
                    score += idf * frequency * 2.2 / (frequency + normalization)
            if score > 0:
                ranked.append((document["doc_id"], score))
        ranked.sort(key=lambda item: (-item[1], item[0]))
        return [doc_id for doc_id, _ in ranked[:top_k]]

    return rank


def retrieve(documents, question, top_k=None):
    return bm25_retriever(documents)(question, top_k)


def check_retrieval(dataset, output, top_k):
    rank = bm25_retriever(dataset["documents"])
    with output.open("w", encoding="utf-8") as stream:
        for question in dataset["questions"]:
            retrieved = rank(question["question"], top_k)
            required = question["source_doc_ids"]
            row = {
                "dataset_id": dataset["dataset_id"],
                "question_id": question["question_id"],
                "system": "flat_bm25_retrieval",
                "retrieved_doc_ids": retrieved,
                "reference_doc_ids": required,
                "all_reference_docs_retrieved": set(required) <= set(retrieved),
            }
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def export_documents(dataset, root):
    input_dir = root / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    for document in dataset["documents"]:
        doc_id = document["doc_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", doc_id):
            raise ValueError(f"Mã tài liệu không hợp lệ: {doc_id}")
        path = input_dir / f"{doc_id}.txt"
        path.write_text(document["text"] + "\n", encoding="utf-8")
    print(f"Đã xuất {len(dataset['documents'])} tài liệu vào {input_dir}")


def compare(dataset, root, output, methods):
    cli = shutil.which("graphrag")
    if cli is None:
        raise SystemExit("Chưa cài GraphRAG hoặc chưa kích hoạt môi trường Python.")
    if not (root / "settings.yaml").is_file():
        raise SystemExit("Chưa tìm thấy settings.yaml. Hãy khởi tạo dự án GraphRAG.")
    errors = 0
    with output.open("w", encoding="utf-8") as stream:
        for question in dataset["questions"]:
            for method in methods:
                command = [
                    cli, "query", "--root", str(root), "--method", method,
                    "--response-type", "Một câu tiếng Việt, kèm trích dẫn nếu có.",
                    "--", question["question"],
                ]
                row = {
                    "dataset_id": dataset["dataset_id"],
                    "question_id": question["question_id"],
                    "system": f"ms_graphrag_{method}",
                    "reference_answer": question["reference_answer"],
                    "reference_doc_ids": question["source_doc_ids"],
                }
                try:
                    result = subprocess.run(
                        command, capture_output=True, encoding="utf-8",
                        errors="replace", timeout=180, check=False,
                        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                    )
                    row.update(
                        status="ok" if result.returncode == 0 and result.stdout.strip() else "error",
                        stdout=result.stdout.strip(),
                        stderr=result.stderr.strip(),
                        exit_code=result.returncode,
                    )
                except subprocess.TimeoutExpired:
                    row.update(status="timeout", stdout="", stderr="Quá 180 giây.", exit_code=None)
                errors += row["status"] != "ok"
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
    print(f"Đã ghi {len(methods) * len(dataset['questions'])} dòng vào {output}. Lượt lỗi: {errors}.")
    return int(errors > 0)


def ollama_request(endpoint, payload):
    request = Request(
        f"http://127.0.0.1:11434/api/{endpoint}",
        json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=180) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Ollama /api/{endpoint} báo HTTP {exc.code}. Kiểm tra tên mô hình bằng ollama list.") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError("Không kết nối được Ollama tại 127.0.0.1:11434 hoặc yêu cầu quá thời gian.") from exc


def get_embeddings(model, inputs):
    data = ollama_request("embed", {"model": model, "input": inputs, "truncate": False})
    vectors = data.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(inputs):
        raise ValueError("Ollama trả về số vector không khớp số văn bản.")
    normalized = []
    dimension = None
    for vector in vectors:
        if not isinstance(vector, list) or not vector or any(
            not isinstance(value, (float, int)) or not math.isfinite(value) for value in vector
        ):
            raise ValueError("Ollama trả về vector không hợp lệ.")
        norm = math.hypot(*vector)
        if norm == 0 or (dimension is not None and len(vector) != dimension):
            raise ValueError("Ollama trả về vector rỗng thông tin hoặc không đồng nhất kích thước.")
        dimension = len(vector)
        normalized.append([value / norm for value in vector])
    return normalized


def fuse_rankings(rankings, top_k):
    scores = Counter()
    for ranking in rankings:
        for position, doc_id in enumerate(ranking, start=1):
            scores[doc_id] += 1 / (60 + position)
    return sorted(scores, key=lambda doc_id: (-scores[doc_id], doc_id))[:top_k]


def clean_generation_context():
    value = int(os.environ.get("KMAI_CLEAN_NUM_CTX", "16384"))
    if value <= 0:
        raise ValueError("KMAI_CLEAN_NUM_CTX must be positive")
    return value


def generate_answer(model, question, context, *, num_ctx=None, usage=None):
    passages = context if isinstance(context, str) else "\n\n".join(
        f"[{doc['doc_id']}] {doc['text']}" for doc in context
    )
    options = {"temperature": 0, "seed": 42}
    if num_ctx is not None:
        options["num_ctx"] = num_ctx
    response = ollama_request("chat", {
        "model": model,
        "stream": False,
        "options": options,
        "messages": [
            {"role": "system", "content": "Trả lời ngắn bằng tiếng Việt dựa trên tài liệu. Trích dẫn mã tài liệu dùng làm căn cứ. Nếu thiếu căn cứ, hãy nói rõ."},
            {"role": "user", "content": f"Tài liệu:\n{passages}\n\nCâu hỏi: {question}"},
        ],
    })
    if usage is not None:
        usage.update(prompt_eval_count=response.get("prompt_eval_count"),
                     eval_count=response.get("eval_count"),
                     done_reason=response.get("done_reason"))
    message = response.get("message")
    answer = message.get("content") if isinstance(message, dict) else None
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Ollama không trả về câu trả lời.")
    return answer.strip()


def run_hybrid(dataset, args):
    documents = dataset["documents"]
    questions = dataset["questions"]
    profile = None
    if args.section5_root is not None:
        import tiktoken
        from graphrag.config.load_config import load_config
        from graphrag_llm.completion import create_completion
        from section5 import PROFILE
        from section5_context import chunk_documents, pack_context

        profile = PROFILE
        config = load_config(root_dir=args.section5_root.resolve())
        model = config.get_completion_model_config(config.local_search.completion_model_id)
        if (model.model != args.chat_model or args.embedding_model != PROFILE["embedding_model"]
                or config.local_search.max_context_tokens != PROFILE["context_token_cap"]):
            raise ValueError("Local and flat model or context budget differ")
        query_tokenizer = create_completion(model).tokenizer
        documents, parents = chunk_documents(
            documents, tiktoken.get_encoding(PROFILE["chunk_encoding"]),
            PROFILE["chunk_size"], PROFILE["chunk_overlap"],
        )
    all_texts = [doc["text"] for doc in documents] + [row["question"] for row in questions]
    vectors = get_embeddings(args.embedding_model, all_texts)
    document_vectors = vectors[:len(documents)]
    by_id = {doc["doc_id"]: doc for doc in documents}
    errors = 0
    with args.output.open("w", encoding="utf-8") as stream:
        for question, query_vector in zip(questions, vectors[len(documents):]):
            dense_order = sorted(
                zip(by_id, document_vectors),
                key=lambda item: (-math.fsum(x * y for x, y in zip(item[1], query_vector)), item[0]),
            )
            dense_rank = [doc_id for doc_id, _ in dense_order]
            bm25_rank = retrieve(documents, question["question"])
            if profile is None:
                retrieved = fuse_rankings([bm25_rank, dense_rank], args.top_k)
                context = [by_id[doc_id] for doc_id in retrieved]
            else:
                ranking = fuse_rankings([bm25_rank, dense_rank], len(by_id))
                context, retrieved, units, used = pack_context(
                    ranking, by_id, parents, query_tokenizer, profile["context_token_cap"], args.top_k,
                )
            row = {
                "dataset_id": dataset["dataset_id"],
                "question_id": question["question_id"],
                "system": "flat_embedding_bm25",
                "embedding_model": args.embedding_model,
                "chat_model": args.chat_model,
                "bm25_rank": bm25_rank,
                "embedding_rank": dense_rank,
                "retrieved_doc_ids": retrieved,
                "reference_answer": question["reference_answer"],
                "reference_doc_ids": question["source_doc_ids"],
                "all_reference_docs_retrieved": set(question["source_doc_ids"]) <= set(retrieved),
                "answer": None,
                "status": "retrieval_only",
            }
            if profile is not None:
                row.update(comparison_profile=profile, context_tokens=used, context_unit_ids=units,
                           ranking_unit="chunk")
            if args.chat_model:
                try:
                    row["answer"] = generate_answer(args.chat_model, question["question"], context)
                    row["status"] = "ok"
                except (RuntimeError, ValueError) as exc:
                    row.update(status="error", error=str(exc))
                    errors += 1
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
    print(f"Đã ghi {len(questions)} dòng vào {args.output}. Lượt sinh câu trả lời lỗi: {errors}.")
    return int(errors > 0)


def main():
    parser = argparse.ArgumentParser(description="Kiểm tra dữ liệu sạch cho pilot S4")
    commands = parser.add_subparsers(dest="command", required=True)
    retrieval = commands.add_parser("check-retrieval")
    retrieval.add_argument("--dataset", type=Path, default=DATASET)
    retrieval.add_argument("--output", type=Path, default=Path("bm25-ket-qua.jsonl"))
    retrieval.add_argument("--top-k", type=int, default=2)
    export = commands.add_parser("export")
    export.add_argument("--dataset", type=Path, default=DATASET)
    export.add_argument("--root", type=Path, required=True)
    comparison = commands.add_parser("compare")
    comparison.add_argument("--dataset", type=Path, default=DATASET)
    comparison.add_argument("--root", type=Path, required=True)
    comparison.add_argument("--output", type=Path, default=Path("so-sanh-ket-qua.jsonl"))
    comparison.add_argument("--method", choices=("basic", "local"))
    hybrid = commands.add_parser("hybrid")
    hybrid.add_argument("--dataset", type=Path, default=DATASET)
    hybrid.add_argument("--embedding-model", required=True)
    hybrid.add_argument("--chat-model")
    hybrid.add_argument("--section5-root", type=Path)
    hybrid.add_argument("--top-k", type=int, default=2)
    hybrid.add_argument("--output", type=Path, default=Path("hybrid-ket-qua.jsonl"))
    args = parser.parse_args()
    try:
        dataset = load_dataset(args.dataset)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Lỗi dữ liệu: {exc}\n")

    if args.command == "check-retrieval":
        if args.top_k < 1:
            parser.error("--top-k phải lớn hơn hoặc bằng 1")
        check_retrieval(dataset, args.output, args.top_k)
        print(f"Đã ghi kết quả truy hồi vào {args.output}")
        return 0
    if args.command == "export":
        export_documents(dataset, args.root)
        return 0
    if args.command == "hybrid":
        if args.top_k < 1:
            parser.error("--top-k phải lớn hơn hoặc bằng 1")
        try:
            return run_hybrid(dataset, args)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            parser.exit(1, f"Lỗi: {exc}\n")
    methods = [args.method] if args.method else ["basic", "local"]
    return compare(dataset, args.root, args.output, methods)


if __name__ == "__main__":
    raise SystemExit(main())
