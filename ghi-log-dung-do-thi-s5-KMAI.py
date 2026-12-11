"""Dựng một chỉ mục pilot sạch riêng và giữ snapshot GraphRAG trước khi gộp."""

import argparse
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import shutil
import subprocess
import sys

import yaml


CLEAN_SHA256 = "7154dfdac9f42c35f9fd40bc1fe7b8ca1448886e728e4e50b3cf5530842a51dc"
TABLE_LAYERS = {
    "text_units.parquet": "chunk",
    "entities.parquet": "merged_description",
    "relationships.parquet": "merged_description",
    "community_reports.parquet": "community_summary",
    "communities.parquet": "community_membership",
}


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(lab, destination):
    pilot = lab / "psca_clean"
    original = pilot / "s4-index"
    dataset = json.loads((pilot / "PSCA-S4-du-lieu-mau.json").read_text(encoding="utf-8-sig"))
    dataset_hash = hashlib.sha256(json.dumps(dataset, sort_keys=True).encode()).hexdigest()
    if dataset_hash != CLEAN_SHA256:
        raise ValueError("Tệp dữ liệu không khớp bộ pilot sạch 4 tài liệu của KMAI.")

    settings = yaml.safe_load((original / "settings.yaml").read_text(encoding="utf-8-sig"))
    for key in ("completion_models", "embedding_models"):
        for model in settings[key].values():
            if model.get("api_base") != "http://127.0.0.1:11434/v1":
                raise ValueError("Bản pilot yêu cầu mô hình chạy trên Ollama cục bộ.")
    if settings["completion_models"]["default_completion_model"]["model"] != "mistral:7b":
        raise ValueError("Chỉ mục mẫu s4-index cần dùng mistral:7b.")
    for key, expected in (("input_storage", "input"), ("output_storage", "output"), ("reporting", "logs")):
        if settings[key].get("base_dir") != expected:
            raise ValueError(f"Đường dẫn {key} phải là {expected} trong chỉ mục riêng.")
    if settings["cache"]["storage"].get("base_dir") != "cache" or settings["vector_store"].get("db_uri") != "output/lancedb":
        raise ValueError("Cache hoặc kho vector không nằm trong chỉ mục riêng.")
    settings.setdefault("snapshots", {})["raw_graph"] = True
    settings.setdefault("cluster_graph", {})["use_lcc"] = True
    if not (original / "prompts").is_dir():
        raise ValueError("Thư mục s4-index thiếu prompts.")

    destination.mkdir(parents=True, exist_ok=False)
    shutil.copytree(original / "prompts", destination / "prompts")
    (destination / "input").mkdir()
    for document in dataset["documents"]:
        path = destination / "input" / f'{document["doc_id"]}.txt'
        path.write_text(document["text"] + "\n", encoding="utf-8")
    (destination / "settings.yaml").write_text(
        yaml.safe_dump(settings, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return dataset_hash


def build(destination, dataset_hash):
    output = destination / "output"
    log = destination / "dung-chi-muc.log"
    with log.open("xb") as stream:
        result = subprocess.run([sys.executable, "-m", "graphrag", "index", "--root", str(destination)],
                                cwd=destination, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise ValueError(f"GraphRAG thoát với mã {result.returncode}. Xem {log}")
    missing = [name for name in TABLE_LAYERS if not (output / name).is_file()]
    if missing:
        raise ValueError("Chưa có đủ bảng chỉ mục: " + ", ".join(missing))
    artifacts = {name: {"layer": layer, "sha256": hash_file(output / name)}
                 for name, layer in TABLE_LAYERS.items()}
    snapshots = [
        path for path in output.rglob("*")
        if path.is_file() and path.suffix in {".json", ".jsonl", ".parquet", ".graphml", ".csv"}
        and path.stem.lower().startswith("raw")
    ]
    artifacts.update({path.relative_to(output).as_posix(): {
        "layer": "pre_merge_snapshot", "sha256": hash_file(path)
    } for path in snapshots})
    report = {
        "scope": "single_clean_index_capture",
        "dataset_sha256": dataset_hash,
        "model": "mistral:7b",
        "use_lcc": True,
        "settings_sha256": hash_file(destination / "settings.yaml"),
        "graphrag_version": "3.3.0",
        "pre_merge_snapshot_found": bool(snapshots),
        "claim_level_grading": "not_performed",
        "artifacts": artifacts,
    }
    manifest = destination / "s5-index-evidence.json"
    manifest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Đã ghi danh sách bằng chứng: {manifest}")
    if not snapshots:
        raise ValueError(f"Chưa nhận diện được snapshot trước gộp. Xem {log} và thư mục {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    try:
        if not args.prepare_only and version("graphrag") != "3.3.0":
            raise ValueError("Hãy chạy bằng Python đã cài GraphRAG 3.3.0.")
        destination = args.out.resolve()
        dataset_hash = prepare(args.lab.resolve(), destination)
        print(f"Đã chuẩn bị chỉ mục riêng: {destination}", flush=True)
        if not args.prepare_only:
            print(f"Đang dựng bằng Mistral. Tiến độ lưu ở {destination / 'dung-chi-muc.log'}", flush=True)
            build(destination, dataset_hash)
    except (OSError, ValueError, KeyError, TypeError, PackageNotFoundError, yaml.YAMLError) as error:
        parser.exit(1, f"Không hoàn tất: {error}\n")


if __name__ == "__main__":
    main()
