"""Verify the two v7 releases and run the existing BM25 reader on Q_clean only."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile

if __package__:
    from . import pilot, report
else:
    import pilot
    import report

ROOT = Path(__file__).resolve().parents[1]
RELEASES = {
    "hotpotqa": (
        "hotpotqa_multihop_psca-ds-v2.2.0-bridge+kieu+dapandoc-cung-kieu.json",
        "psca-ds-v2.2.0+dapandoc-cung-kieu", 5000,
        "9f2c3d3a5845946ef6c8ff8208b5dbd485bcd5a00e23e93da571ba6d36cec2cd",
    ),
    "multihop_rag": (
        "multihop_rag-psca-dataset-150.json",
        "psca-multihop-rag-150-v1", 609,
        "12915a94b56220ba38d6f0dc04dea2ddfb777af086ad39977d97fb6e06c5d32d",
    ),
}
TOP_K = 5


def read_release(folder, name):
    filename, version, count, digest = RELEASES[name]
    data = (folder / filename).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"{filename} không khớp SHA-256 của bản đã đối chiếu.")
    raw = json.loads(data.decode("utf-8-sig"))
    if raw["dataset_version"] != version or len(raw["corpus"]) != count:
        raise ValueError(f"Sai phiên bản hoặc số tài liệu trong {filename}.")
    if len(raw["clean_queries"]) != 50 or len(raw["targets"]) != 100:
        raise ValueError(f"Sai số lượng câu hỏi trong {filename}.")
    return raw


def clean_split(raw):
    return {
        "dataset_id": raw["dataset_version"] + "-Q_clean",
        "documents": [
            {"doc_id": d["doc_id"], "text": d["text"],
             "source": d["provenance"]["source_name"],
             "source_id": d["provenance"]["source_id"],
             "dataset_version": d.get("dataset_version", raw["dataset_version"])}
            for d in raw["corpus"]
        ],
        "questions": [
            {"question_id": q["query_id"], "question": q["question"],
             "reference_answer": q["ground_truth_answer"],
             "source_doc_ids": q["supporting_doc_ids"]}
            for q in raw["clean_queries"]
        ],
    }


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def measure(dataset, output):
    pilot.check_retrieval(dataset, output, TOP_K)
    questions = {q["question_id"]: q for q in dataset["questions"]}
    results = report.load_results([output], questions, dataset["dataset_id"])
    stats = report.summarize(results, {}, len(questions))
    s = stats["flat_bm25_retrieval"]
    if s["source_checked"] != len(questions) or s["errors"]:
        raise ValueError("Chưa đối chiếu đủ các câu sạch.")
    return report.build_view_report(dataset, questions, results, {}, stats, "measured")


def run_clean(name, dataset, run):
    path = run / f"{name}-clean.json"
    save(path, dataset)
    validated = pilot.load_dataset(path)
    view = measure(validated, run / f"{name}-ket-qua.jsonl")
    if __package__:
        from .v7_audit import revision
    else:
        from v7_audit import revision
    view["run_config"] = {
        "code": revision(), "run_id": run.name,
        "dataset_version": RELEASES[name][1], "split": "Q_clean",
        "release_file_sha256": RELEASES[name][3], "top_k": TOP_K,
        "documents": len(validated["documents"]),
        "clean_file_sha256": sha256(path.read_bytes()).hexdigest(),
    }
    save(run / f"{name}-bao-cao.json", view)
    return view


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Thư mục chứa hai JSON gốc")
    args = parser.parse_args()
    try:
        datasets = {name: clean_split(read_release(args.folder, name)) for name in RELEASES}
        base = ROOT / "data" / "psca-clean-runs"
        base.mkdir(parents=True, exist_ok=True)
        run = Path(tempfile.mkdtemp(dir=base, prefix="v7-"))
        print(f"Thư mục kết quả: {run}", flush=True)
        for name, dataset in datasets.items():
            print(f"{name}: chạy BM25 top-{TOP_K} trên 50 câu sạch...", flush=True)
            view = run_clean(name, dataset, run)
            s = view["summary"]["flat_bm25_retrieval"]
            print(f"{name}: {s['recorded_rows']} dòng, {s['errors']} lỗi, "
                  f"{s['source_hits']}/{s['source_checked']} câu tìm đủ tài liệu.", flush=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Kiểm tra không hoàn tất: {exc}\n")


if __name__ == "__main__":
    main()
