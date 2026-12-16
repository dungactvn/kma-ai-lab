"""Build or reuse a local GraphRAG 3.3.0 index for exactly one verified v7 split."""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

if __package__:
    from .pilot import export_documents, load_dataset
else:
    from pilot import export_documents, load_dataset


def prepare(settings, chat):
    for table, name in (("completion_models", chat), ("embedding_models", "nomic-embed-text")):
        for model in settings[table].values():
            model.update(model=name, api_base="http://127.0.0.1:11434/v1", api_key="ollama")
            model["model_provider"] = "openai"
            if "auth_method" in model:
                model["auth_method"] = "api_key"
            for field in ("azure_endpoint", "api_version", "deployment_name", "deployment"):
                model.pop(field, None)
    settings.setdefault("cluster_graph", {})["use_lcc"] = False
    settings.setdefault("chunking", {}).update(type="tokens", size=1200, overlap=100, encoding_model="o200k_base")
    settings.setdefault("vector_store", {})["db_uri"] = "output/lancedb"
    settings["vector_store"]["vector_size"] = 768
    for key, directory in (("input_storage", "input"), ("output_storage", "output"), ("reporting", "logs")):
        settings.setdefault(key, {})["base_dir"] = directory
    settings.setdefault("cache", {}).setdefault("storage", {})["base_dir"] = "cache"
    return settings


def signature(root, dataset, chat, digests):
    files = [root / "settings.yaml", *sorted((root / "prompts").rglob("*.txt"))]
    return dict(version="3.3.0", chat_model=chat, embedding_model="nomic-embed-text",
                use_lcc=False, community_level=2, chunk_size=1200, overlap=100, encoding="o200k_base",
                dataset_sha256=sha256(dataset.read_bytes()).hexdigest(), model_digests=digests,
                files={p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in files})


def require_index(root):
    tables = ("documents", "text_units", "entities", "communities", "relationships", "community_reports")
    if not all((root / "output" / (t + ".parquet")).is_file() for t in tables):
        raise ValueError("Thiếu bảng GraphRAG.")
    if not (root / "output/lancedb").is_dir():
        raise ValueError("Thiếu cơ sở dữ liệu vector.")


def run(root, dataset, chat, digests, build, prepare_only=False):
    import yaml
    from graphrag.config.load_config import load_config
    if version("graphrag") != "3.3.0":
        raise ValueError("Cần GraphRAG 3.3.0")
    marker = root / "kmai-index.json"
    settings = root / "settings.yaml"
    pending = root / "pending.json"
    if not marker.is_file():
        if not build:
            raise ValueError("Chưa có chỉ mục.")
        if not pending.exists():
            root.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=root.parent) as tmp:
                staging = Path(tmp) / "index"
                staging.mkdir()
                subprocess.run([sys.executable, "-m", "graphrag", "init", "--root", str(staging)],
                               check=True, cwd=staging, input=b"\n\n")
                template = staging / settings.name
                cfg = prepare(yaml.safe_load(template.read_text(encoding="utf-8-sig")), chat)
                template.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
                export_documents(load_dataset(dataset), staging)
                meta = signature(staging, dataset, chat, digests)
                (staging / pending.name).write_text(json.dumps(meta), encoding="utf-8")
                staging.rename(root)
        if json.loads(pending.read_text(encoding="utf-8")) != signature(root, dataset, chat, digests):
            raise ValueError("Cấu hình dựng dở đã thay đổi.")
        config = load_config(root_dir=root)
        for models in (config.completion_models, config.embedding_models):
            if any(str(m.api_base).rstrip("/") != "http://127.0.0.1:11434/v1" for m in models.values()):
                raise ValueError("Chỉ dùng Ollama cục bộ.")
        if prepare_only:
            return
        subprocess.run([sys.executable, "-m", "graphrag", "index", "--root", str(root)],
                       check=True, cwd=root)
        require_index(root)
        pending.replace(marker)
    if json.loads(marker.read_text(encoding="utf-8")) != signature(root, dataset, chat, digests):
        raise ValueError("Sai dữ liệu, mô hình hoặc cấu hình.")
    require_index(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--chat", required=True)
    parser.add_argument("--digests-file", type=Path)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    if not args.prepare_only and not args.digests_file:
        parser.error("--digests-file is required for actual builds and queries")
    run(args.root.resolve(), args.dataset.resolve(), args.chat,
        {} if args.prepare_only else json.loads(args.digests_file.read_text(encoding="utf-8")),
        args.build or args.prepare_only, args.prepare_only)
