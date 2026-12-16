"""Build the offline HotpotQA calibration and evaluation corpora."""
import argparse
from hashlib import sha256
from pathlib import Path

from . import check_clean_v7 as v7
from .v7_audit import revision


def partition(docs):
    if len(docs) != 5000 or len({r["doc_id"] for r in docs}) != 5000:
        raise ValueError("Cần 5.000 ID tài liệu riêng biệt.")
    ordered = sorted(docs, key=lambda r: sha256(r["doc_id"].encode("utf-8")).digest())
    left, right = ordered[:2500], ordered[2500:]
    for field in ("text", "source_id"):
        if any(not isinstance(d.get(field), str) or not d[field].strip() for d in docs):
            raise ValueError("Thiếu " + field)
        if {d[field].strip() for d in left} & {d[field].strip() for d in right}:
            raise ValueError("Hai tập trùng " + field)
    return left, right


def split(folder, out):
    data = v7.clean_split(v7.read_release(folder, "hotpotqa"))
    parts = partition(data["documents"])
    out.mkdir(parents=True, exist_ok=False)
    info = dict(order="SHA-256(doc_id UTF-8) ascending", dataset_id=data["dataset_id"],
                release_sha256=v7.RELEASES["hotpotqa"][3], code=revision(), files={})
    for name, rows in zip(("calibration", "evaluation"), parts):
        path = out / (name + ".json")
        v7.save(path, dict(documents=rows, require_source_id=True, split=name))
        info["files"][name] = dict(n=len(rows), sha256=sha256(path.read_bytes()).hexdigest())
    v7.save(out / "manifest.json", info)
    print("OK HotpotQA 2500/2500 · Không trùng ID, văn bản hoặc source_id.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    split(args.folder, args.out)
