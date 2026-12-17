"""Clean retrieval, generation and independent optional answer review on v7."""
from contextlib import closing
from hashlib import sha256
import json
import math
import sqlite3
from urllib.request import urlopen
from urllib.error import URLError

from . import check_clean_v7 as v7, pilot, report, v7_trace
from .attribution_audit import binary_judge
from .v7_audit import RULE, revision, decision
from .v7_cloud import Cloud, CloudStop, PROVIDERS

EMBED = "nomic-embed-text"
SYSTEM = {"bm25": "flat_bm25_retrieval", "dense": "flat_dense",
          "hybrid": "flat_embedding_bm25", "local": "ms_graphrag_local"}
WINDOW = 1600
BATCH = 16
RUBRIC = ("Is the candidate's answer to the question factually equivalent to the reference? "
          "Accept translation and paraphrase. Require every requested part. Ignore citation "
          "formatting. Reject contradictions, mere mentions and refusals.")


def installed_models(required):
    try:
        with urlopen("http://127.0.0.1:11434/api/tags", timeout=10) as response:
            items = json.load(response)["models"]
    except (URLError, OSError, ValueError, KeyError) as exc:
        raise RuntimeError("Không đọc được danh sách mô hình. Kiểm tra Ollama trên cổng 11434.") from exc
    available = {item["name"]: item["digest"] for item in items}
    found = {}
    for name in sorted(required):
        digest = available.get(name) or available.get(name + ":latest")
        if not digest:
            raise ValueError(f"Thiếu mô hình {name}. Kiểm tra ollama list.")
        found[name] = digest
    return found


def cached_vectors(texts, digest, cache, progress):
    """Persist completed batches. Never mix different revisions or vector dimensions."""
    with closing(sqlite3.connect(cache, timeout=15)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, value TEXT)")
        dim = None
        for offset in range(0, len(texts), BATCH):
            batch = texts[offset:offset+BATCH]
            keys = [sha256((digest + "\0" + t).encode()).hexdigest() for t in batch]
            vectors, todo = {}, {}
            for key, value in zip(keys, batch):
                hit = db.execute("SELECT value FROM vectors WHERE key=?", (key,)).fetchone()
                if hit:
                    vectors[key] = json.loads(hit[0])
                else:
                    todo[key] = value
            if todo:
                fresh = pilot.get_embeddings(EMBED, list(todo.values()))
                vectors.update(zip(todo, fresh, strict=True))
            for key in keys:
                vector = vectors[key]
                dim = dim or len(vector)
                if not dim or len(vector) != dim or not math.isclose(math.hypot(*vector), 1, abs_tol=1e-5):
                    raise ValueError("Vector không đồng nhất. Kiểm tra bộ nhớ đệm và mô hình nhúng.")
            with db:
                db.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?)",
                               [(key, json.dumps(vectors[key])) for key in todo])
            progress(f"Embedding · {offset + len(batch)}/{len(texts)} đoạn và câu hỏi")
            for key in keys:
                yield vectors[key]


def dense_ranker(dataset, digest, cache, progress):
    docs, questions = dataset["documents"], dataset["questions"]
    parts, counts = [], []
    for d in docs:
        text = d["text"]
        blocks = [text[i:i+WINDOW] for i in range(0, len(text), WINDOW) if text[i:i+WINDOW].strip()]
        parts.extend("search_document: " + block for block in blocks)
        counts.append(len(blocks))
    parts.extend("search_query: " + q["question"] for q in questions)
    vectors = cached_vectors(parts, digest, cache, progress)
    matrix = []
    for n in counts:
        group = [next(vectors) for _ in range(n)]
        pooled = list(map(math.fsum, zip(*group)))
        norm = math.hypot(*pooled)
        if not norm:
            raise ValueError("Vector tài liệu bằng 0 sau khi gộp.")
        matrix.append([x / norm for x in pooled])
    queries = dict(zip((q["question_id"] for q in questions), vectors, strict=True))
    ids = [doc["doc_id"] for doc in docs]
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        matrix = np.asarray(matrix, dtype=float)

    def rank(q):
        vector = queries[q["question_id"]]
        if np is not None:
            scores = np.einsum("ij,j->i", matrix, vector)
        else:
            scores = [math.sumprod(row, vector) if hasattr(math, "sumprod") else
                      math.fsum(a*b for a, b in zip(row, vector)) for row in matrix]
        return [key for key, _ in sorted(zip(ids, scores), key=lambda pair: (-pair[1], pair[0]))]
    return rank


def flat(dataset, mode, chat, digests, work, raw, progress, cloud=None, *, num_ctx=None):
    docs = dataset["documents"]
    by_id = {doc["doc_id"]: doc for doc in docs}
    lexical = pilot.bm25_retriever(docs) if mode != "dense" else None
    dense = dense_ranker(dataset, digests[EMBED], work.parent / "vectors-v7.sqlite", progress) \
        if mode != "bm25" else None
    with raw.open("w", encoding="utf-8") as stream:
        for i, q in enumerate(dataset["questions"], 1):
            progress(f"{mode.upper()} · Câu {i}/{len(dataset['questions'])}")
            ranks = []
            if lexical:
                ranks.append(lexical(q["question"]))
            if dense:
                ranks.append(dense(q))
            ids = pilot.fuse_rankings(ranks, v7.TOP_K) if mode == "hybrid" else ranks[0][:v7.TOP_K]
            row = dict(dataset_id=dataset["dataset_id"], system=SYSTEM[mode], question_id=q["question_id"],
                       reference_doc_ids=q["source_doc_ids"], retrieved_doc_ids=ids,
                       all_reference_docs_retrieved=set(q["source_doc_ids"]) <= set(ids),
                       status="retrieval_only", chat_model=chat)
            if chat:
                try:
                    context = [by_id[key] for key in ids]
                    if cloud and chat in cloud.models.values():
                        answer = cloud.answer(chat, q["question"], context)
                    else:
                        size = num_ctx if num_ctx is not None else pilot.clean_generation_context()
                        row["ollama_generation"] = {"num_ctx": size}
                        answer = pilot.generate_answer(chat, q["question"], context, num_ctx=size,
                                                       usage=row["ollama_generation"])
                    row.update(status="ok", answer=answer)
                except (CloudStop, RuntimeError, ValueError, OSError) as exc:
                    row.update(status="error", error=str(exc))
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()


def evaluate(name, dataset, work, mode, chat, judge, progress, graph):
    started = v7_trace.now()
    path = work / f"{name}-clean.json"
    v7.save(path, dataset)
    data = pilot.load_dataset(path)
    raw = work / f"{name}-ket-qua.jsonl"
    selected = {m for m in (chat, judge) if m in PROVIDERS}
    if mode == "local" and chat in PROVIDERS:
        raise ValueError("GraphRAG Local cần mô hình sinh Ollama.")
    cloud = Cloud(selected) if selected else None
    required = {m for m in (chat, judge, EMBED if mode != "bm25" else None) if m and m not in selected}
    chat_provider = chat if chat in selected else ("ollama" if chat else None)
    judge_provider = judge if judge in selected else ("ollama" if judge else None)
    if cloud:
        chat = cloud.models.get(chat, chat)
        judge = cloud.models.get(judge, judge)
    digests = installed_models(required) if required else {}
    cfg = dict(run_id=work.name, code=revision(), chat_provider=chat_provider, judge_provider=judge_provider,
               dataset_version=v7.RELEASES[name][1], split="Q_clean", mode=mode,
               documents=len(data["documents"]), release_file_sha256=v7.RELEASES[name][3],
               clean_file_sha256=sha256(path.read_bytes()).hexdigest(), chat_model=chat,
               judge_model=judge, model_digests=digests,
               embedding_model=EMBED if mode != "bm25" else None,
               top_k=None if mode == "local" else v7.TOP_K)
    if mode == "local":
        cfg["context_policy"] = "graphrag_local_default"
        cfg["graph_index"] = graph(path, raw, digests)
    else:
        if chat_provider == "ollama":
            cfg.update(generation_seed=42, generation_temperature=0,
                       num_ctx=pilot.clean_generation_context())
        if chat:
            cfg["context_policy"] = "retrieved_documents"
        if mode != "bm25":
            cfg.update(embedding_window_chars=WINDOW, pooling="mean_normalized", similarity="cosine")
        if mode == "hybrid":
            cfg["rrf_k"] = 60
        flat(data, mode, chat, digests, work, raw, progress, cloud, num_ctx=cfg.get("num_ctx"))
    questions = {q["question_id"]: q for q in data["questions"]}
    rows = report.load_results([raw], questions, data["dataset_id"])
    if set(rows) != {(SYSTEM[mode], qid) for qid in questions}:
        raise ValueError("Thiếu câu hoặc sai hệ truy hồi. Kiểm tra JSONL.")
    grades, failed, raw_scores = {}, set(), {}
    if judge:
        cfg["grade_rule"] = RULE
        cfg["judge_rubric"] = RUBRIC
        for i, (key, row) in enumerate(rows.items(), 1):
            if row.get("status") != "ok" or not row.get("answer"):
                continue
            progress(f"Chấm bằng {judge} · {i}/{len(rows)}")
            q = questions[key[1]]
            try:
                grade = cloud.judge if judge_provider in PROVIDERS else binary_judge
                raw_scores[key] = int(grade(judge, RUBRIC, dict(
                    question=q["question"], reference=q["reference_answer"], candidate=row["answer"])))
                grades[key] = decision(q["reference_answer"], row["answer"], raw_scores[key])[0]
            except (CloudStop, ValueError, RuntimeError, KeyError, TypeError, OSError):
                failed.add(key)
    stats = report.summarize(rows, grades, len(questions))
    view = report.build_view_report(data, questions, rows, grades, stats, "measured")
    if cloud:
        cfg["cloud_calls"] = cloud.calls
        view["cloud_error"] = cloud.error
    view["run_config"] = cfg
    view["judge_errors"] = len(failed)
    for item in view["rows"]:
        key = item["system"], item["question_id"]
        if key in failed:
            item["judge_error"] = True
        if key in grades:
            item.update(judge_correct=raw_scores[key],
                        grade_source=RULE if raw_scores[key] != grades[key] else "judge")
        if rows[key].get("error"):
            item["error"] = rows[key]["error"] if mode != "local" else "Xem JSONL trong thư mục lượt chạy."
    report.save_review(work / "phieu-cham.csv", rows, questions, grades)
    v7.save(work / f"{name}-bao-cao.json", view)
    v7_trace.record(work, name, "evaluate", started)
    return view
