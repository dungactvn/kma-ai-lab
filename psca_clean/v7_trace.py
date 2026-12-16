"""Local integrity records for completed clean v7 reports."""
import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "kmai-clean-v7/1"


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(name, flow):
    if name not in ("hotpotqa", "multihop_rag") or flow not in ("bm25", "evaluate", "resume"):
        raise ValueError("Unknown dataset or workflow")
    paths = [f"{name}-bao-cao.json", f"{name}-ket-qua.jsonl"]
    if flow != "resume":
        paths.append(f"{name}-clean.json")
    if flow != "bm25":
        paths.append("phieu-cham.csv")
    return paths


def record(folder, name, flow, started):
    # Only hash files created by this workflow. Never collect the environment or logs.
    hashes = {key: digest(folder / key) for key in files(name, flow)}
    info = dict(schema=SCHEMA, dataset=name, workflow=flow, run_id=folder.name,
                started_utc=started, finished_utc=now(), python=platform.python_version(),
                sha256=hashes)
    target = folder / f"{name}-trace.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)


def verify(path):
    info = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(info, dict) or info.get("schema") != SCHEMA:
        raise ValueError("Unknown trace schema")
    name = info["dataset"]
    expected = files(name, info["workflow"])
    hashes = info["sha256"]
    if not isinstance(hashes, dict) or set(hashes) != set(expected):
        raise ValueError("Unexpected file list")
    for key in expected:
        artifact = path.parent / key
        if artifact.is_symlink() or not artifact.is_file() or digest(artifact) != hashes[key]:
            raise ValueError(f"Missing file or SHA-256 mismatch: {key}")
    report = json.loads((path.parent / expected[0]).read_text(encoding="utf-8"))
    if report["run_config"]["run_id"] != info["run_id"]:
        raise ValueError("Run ID mismatch")
    return len(expected)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.trace:
        try:
            print(f"{path.name}: {verify(path)} files | SHA-256 OK")
        except (ValueError, TypeError, KeyError, OSError) as exc:
            parser.exit(1, f"{path}: {exc}\n")
