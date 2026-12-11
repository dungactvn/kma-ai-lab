"""Kiểm tra SHA-256 của các tệp bằng chứng pilot S5 đã lưu."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import BadZipFile, ZipFile


PROJECT = Path(__file__).resolve().parent.parent
PILOT = PROJECT / "Paper" / "ket-qua" / "s5-pilot"
EXPECTED_FILES = {
    "ket-qua-s5.jsonl",
    "communities.parquet",
    "community_reports.parquet",
    "documents.parquet",
    "entities.parquet",
    "raw_entities.parquet",
    "raw_relationships.parquet",
    "relationships.parquet",
    "text_units.parquet",
}


def verify(review_path, evidence_path):
    review = json.loads(review_path.read_text(encoding="utf-8-sig"))
    if review.get("schema_version") != "kmai-s5-independent-pilot-1":
        raise ValueError("Tệp không phải báo cáo chấm độc lập pilot S5.")
    expected = review.get("evidence_hashes")
    if not isinstance(expected, dict) or expected.keys() != EXPECTED_FILES:
        raise ValueError("Báo cáo phải có đủ danh sách chín tệp bằng chứng pilot.")
    if any(
        not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
        for digest in expected.values()
    ):
        raise ValueError("Báo cáo chứa mã SHA-256 không hợp lệ.")

    matches = 0
    with ZipFile(evidence_path) as archive:
        members = defaultdict(list)
        for member in archive.infolist():
            if not member.is_dir():
                name = PurePosixPath(member.filename.replace("\\", "/")).name
                if name in expected:
                    members[name].append(member)

        for name, wanted in expected.items():
            candidates = members[name]
            if not candidates:
                print(f"THIẾU  {name}")
                continue
            if len(candidates) != 1:
                print(f"TRÙNG  {name}: có {len(candidates)} tệp cùng tên trong ZIP")
                continue

            digest = hashlib.sha256()
            with archive.open(candidates[0]) as stream:
                for block in iter(lambda: stream.read(128 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() == wanted.lower():
                matches += 1
                print(f"KHỚP   {name}")
            else:
                print(f"SAI    {name}")

    print(f"Khớp SHA-256: {matches}/{len(expected)} tệp.")
    return 0 if matches == len(expected) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path,
                        default=PILOT / "cham-doc-lap" / "PSCA-S5-pilot-cham-doc-lap.json")
    parser.add_argument("--evidence", type=Path,
                        default=PILOT / "mistral-5-tang" / "S5-pilot-Mistral-bang-chung.zip")
    args = parser.parse_args()
    try:
        return verify(args.review, args.evidence)
    except (OSError, ValueError, BadZipFile) as exc:
        parser.exit(1, f"Lỗi kiểm tra bằng chứng: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
