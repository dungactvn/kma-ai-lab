"""Run a matched clean Section 5 comparison in a fresh working directory."""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import shutil
import subprocess
import sys

from pilot import export_documents, load_dataset

PROFILE = {
    "id": "psca-section5-clean-v1",
    "use_lcc": False,
    "chunk_size": 1200,
    "chunk_overlap": 100,
    "chunk_encoding": "o200k_base",
    "context_token_cap": 4000,
    "community_level": 2,
    "embedding_model": "nomic-embed-text",
}
PILOT = Path(__file__).resolve().parent
TEMPLATE = PILOT / "templates" / "clean"
MODELS = {"mistral": "mistral:7b", "qwen": "psca-qwen25-7b"}


def prepare(template, dataset, root, model_name):
    import yaml

    settings = yaml.safe_load((template / "settings.yaml").read_text(encoding="utf-8-sig"))
    for key, directory in (("input_storage", "input"), ("output_storage", "output"),
                           ("reporting", "logs")):
        if settings[key]["base_dir"] != directory:
            raise ValueError(f"Unexpected {key} path")
    if (settings["cache"]["storage"]["base_dir"] != "cache"
            or settings["vector_store"]["db_uri"] != "output/lancedb"):
        raise ValueError("Index storage must stay in the fresh run directory")
    for table in ("completion_models", "embedding_models"):
        for model in settings[table].values():
            if model["api_base"] != "http://127.0.0.1:11434/v1":
                raise ValueError("Section 5 requires local Ollama")
    local = settings["local_search"]
    chat_model = MODELS[model_name]
    settings["completion_models"][local["completion_model_id"]]["model"] = chat_model
    for section in settings.values():
        if isinstance(section, dict):
            for field, value in section.items():
                if field.endswith("prompt") and not (template / value).is_file():
                    raise ValueError(f"Missing prompt: {value}")
    embedding = settings["embedding_models"][local["embedding_model_id"]]["model"]
    if embedding != PROFILE["embedding_model"]:
        raise ValueError("Embedding model differs from comparison profile")
    for field in ("graph_prompt", "text_prompt"):
        path = Path(settings["community_reports"][field])
        if path.parent != Path("prompts"):
            raise ValueError("Community report prompt must use the original template")
        prompt = (template / path).read_text(encoding="utf-8-sig")
        if "Additional report quality requirements:" in prompt or "TC-RUANGUON" in prompt:
            raise ValueError("Source-retention prompt ablation cannot enter this comparison")

    settings["cluster_graph"]["use_lcc"] = PROFILE["use_lcc"]
    settings["chunking"].update(type="tokens", size=PROFILE["chunk_size"],
                                overlap=PROFILE["chunk_overlap"], encoding_model=PROFILE["chunk_encoding"])
    local["max_context_tokens"] = PROFILE["context_token_cap"]
    settings["snapshots"]["raw_graph"] = True
    root.mkdir(parents=True, exist_ok=False)
    shutil.copytree(template / "prompts", root / "prompts")
    (root / "settings.yaml").write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    export_documents(dataset, root)
    return chat_model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--model", choices=MODELS, default="mistral")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    dataset_path = args.dataset.resolve()
    root = args.out.resolve()
    try:
        if not args.prepare_only and version("graphrag") != "3.3.0":
            raise ValueError("Install GraphRAG 3.3.0 in this Python environment")
        dataset = load_dataset(dataset_path)
        chat_model = prepare(TEMPLATE, dataset, root, args.model)
        top_k = 5 if dataset["dataset_id"] == "psca-ds-v2.1.0-multihop-rag-clean" else 2
        prefix = [sys.executable, "-X", "utf8"]
        commands = (
            ["-m", "graphrag", "index", "--root", str(root)],
            [str(PILOT / "graph_context.py"), "--root", str(root), "--method", "local",
             "--community-level", str(PROFILE["community_level"]), "--output", str(root / "local.jsonl")],
            [str(PILOT / "pilot.py"), "hybrid", "--section5-root", str(root), "--top-k", str(top_k),
             "--embedding-model", PROFILE["embedding_model"], "--chat-model", chat_model,
             "--output", str(root / "hybrid.jsonl")],
        )
        manifest = {
            "profile": PROFILE, "dataset_id": dataset["dataset_id"], "chat_model": chat_model,
            "flat_top_k": top_k, "required_graphrag_version": "3.3.0",
            "sha256": {"dataset": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
                       **{p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in [root / "settings.yaml", *sorted((root / "prompts").glob("*.txt"))]}},
            "status": "prepared",
        }
        def save_manifest():
            (root / "section5-run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        save_manifest()
        if args.prepare_only:
            return
        with (root / "section5.log").open("xb") as log:
            for number, command in enumerate(commands):
                manifest["status"] = ("building_index", "running_local", "running_hybrid")[number]
                save_manifest()
                if number:
                    command += ["--dataset", str(dataset_path)]
                subprocess.run(prefix + command, cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True)
        manifest["status"] = "complete"
        save_manifest()
    except (OSError, ValueError, KeyError, ImportError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}. See {root / 'section5.log'} if a run was started.\n")


if __name__ == "__main__":
    main()
