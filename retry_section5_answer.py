"""Retry failed Section 5 hybrid answers using their recorded retrieval results."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parent / "psca_clean"))

from pilot import fuse_rankings, generate_answer, load_dataset
from section5 import PROFILE
from section5_context import chunk_documents, pack_context


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def tokenizers(run, profile, model_name):
    import tiktoken
    from graphrag.config.load_config import load_config
    from graphrag_llm.completion import create_completion

    config = load_config(root_dir=run)
    model = config.get_completion_model_config(config.local_search.completion_model_id)
    if model.model != model_name or config.local_search.max_context_tokens != profile["context_token_cap"]:
        raise ValueError("The run's model or context budget differs from its manifest.")
    return tiktoken.get_encoding(profile["chunk_encoding"]), create_completion(model).tokenizer


def publish(path, contents):
    """Publish a complete file without replacing an existing result."""
    with NamedTemporaryFile(dir=path.parent, prefix=".psca-retry-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(contents)
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        if os.name == "nt":
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_checkpoint(path, original, original_hash):
    recovered = json.loads(path.read_text(encoding="utf-8"))
    if (set(recovered) != {"answer", "original_hybrid_sha256", "question_id", "recovered_at_utc"}
            or recovered["original_hybrid_sha256"] != original_hash
            or recovered["question_id"] != original["question_id"]
            or not isinstance(recovered["answer"], str) or not recovered["answer"].strip()
            or not isinstance(recovered["recovered_at_utc"], str)):
        raise ValueError(f"Recovery checkpoint differs from the original run: {path}")
    return recovered


def retry(run, dataset_path, question_id=None):
    previous = run / "hybrid.jsonl"
    output = run / "hybrid-recovered.jsonl"
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    manifest = json.loads((run / "section5-run.json").read_text(encoding="utf-8-sig"))
    profile = manifest["profile"]
    if profile != PROFILE:
        raise ValueError("The saved comparison profile differs from the installed profile.")
    if sha256(dataset_path.read_bytes()) != manifest["sha256"]["dataset"]:
        raise ValueError("Dataset SHA-256 differs from the original run.")
    if sha256((run / "settings.yaml").read_bytes()) != manifest["sha256"]["settings.yaml"]:
        raise ValueError("GraphRAG settings differ from the original run.")
    dataset = load_dataset(dataset_path)
    questions = {row["question_id"]: row for row in dataset["questions"]}
    original = previous.read_bytes()
    lines = original.splitlines(keepends=True)
    rows = [json.loads(line) for line in lines]
    ids = [row["question_id"] for row in rows]
    failed = [row["question_id"] for row in rows if row["status"] != "ok"]
    if ids != list(questions) or not failed or (question_id is not None and failed != [question_id]):
        raise ValueError("Expected the original question sequence and the requested failed rows.")
    model = manifest["chat_model"]
    for qid in failed:
        row = rows[ids.index(qid)]
        question = questions[qid]
        if (row["status"] != "error" or row["answer"] is not None
                or row["system"] != "flat_embedding_bm25"
                or row["ranking_unit"] != "chunk"
                or row["comparison_profile"] != profile or row["chat_model"] != model
                or row["embedding_model"] != profile["embedding_model"]
                or row["dataset_id"] != dataset["dataset_id"] or row["dataset_id"] != manifest["dataset_id"]
                or row["reference_doc_ids"] != question["source_doc_ids"]
                or row["reference_answer"] != question["reference_answer"]):
            raise ValueError(f"{qid}: row does not match the saved hybrid run.")

    chunk_tokenizer, query_tokenizer = tokenizers(run, profile, model)
    chunks, parents = chunk_documents(
        dataset["documents"], chunk_tokenizer, profile["chunk_size"], profile["chunk_overlap"]
    )
    by_id = {chunk["doc_id"]: chunk for chunk in chunks}
    contexts = {}
    for qid in failed:
        row = rows[ids.index(qid)]
        ranking = fuse_rankings([row["bm25_rank"], row["embedding_rank"]], len(by_id))
        context, retrieved, units, tokens = pack_context(
            ranking, by_id, parents, query_tokenizer, profile["context_token_cap"], manifest["flat_top_k"]
        )
        if (retrieved, units, tokens) != (row["retrieved_doc_ids"], row["context_unit_ids"], row["context_tokens"]):
            raise ValueError(f"{qid}: reconstructed context differs from recorded retrieval.")
        contexts[qid] = context

    original_hash = sha256(original)
    batch = question_id is None
    if batch:
        checkpoints = run / ("hybrid-recovery-" + original_hash)
        checkpoints.mkdir(exist_ok=True)

    errors = []
    for qid in failed:
        position = ids.index(qid)
        row = rows[position]
        checkpoint = checkpoints / f"{qid}.json" if batch else None
        if checkpoint is not None and checkpoint.is_file():
            recovery = read_checkpoint(checkpoint, row, original_hash)
        else:
            print(f"Retrying {qid} with the saved {row['context_tokens']}-token context and model {model}.", flush=True)
            try:
                answer = generate_answer(model, questions[qid]["question"], contexts[qid])
            except (RuntimeError, ValueError) as error:
                errors.append(f"{qid}: {error}")
                continue
            recovery = {"question_id": qid, "answer": answer, "original_hybrid_sha256": original_hash,
                        "recovered_at_utc": datetime.now(timezone.utc).isoformat()}
            if checkpoint is not None:
                try:
                    publish(checkpoint, json.dumps(recovery, ensure_ascii=False).encode("utf-8"))
                except FileExistsError:
                    recovery = read_checkpoint(checkpoint, row, original_hash)

        row["answer"] = recovery["answer"]
        row["status"] = "ok"
        row["recovery"] = {"original_error": row.pop("error"), "original_hybrid_sha256": original_hash,
                           "recovered_at_utc": recovery["recovered_at_utc"]}
        line_end = b"\r\n" if lines[position].endswith(b"\r\n") else b"\n"
        lines[position] = json.dumps(row, ensure_ascii=False).encode("utf-8") + line_end
    if errors:
        raise RuntimeError("Answers remain unrecovered:\n" + "\n".join(errors))
    if sha256(previous.read_bytes()) != original_hash:
        raise ValueError("Original hybrid output changed while retrying; no merged output was written.")
    publish(output, b"".join(lines))
    return output, len(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--question")
    selector.add_argument("--all-failed", action="store_true", help="Retry all failures and save successes for resumption")
    args = parser.parse_args()
    try:
        output, count = retry(args.run.resolve(), args.dataset.resolve(), args.question)
    except (OSError, ValueError, ImportError, KeyError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved {count} OK rows: {output}")


if __name__ == "__main__":
    main()
