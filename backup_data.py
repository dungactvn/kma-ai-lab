"""Export committed local SQLite data without journal sidecars."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


def export_data(source, output):
    source = Path(source).resolve()
    output = Path(output)
    if output.suffix.lower() != ".zip" or output.is_symlink():
        raise ValueError("Đích sao lưu phải là tệp .zip và không phải liên kết.")
    output = output.resolve()
    if not (source / "kmai.sqlite3").is_file():
        raise ValueError("Không tìm thấy kmai.sqlite3 trong thư mục dữ liệu.")
    if output.is_relative_to(source):
        raise ValueError("Đặt tệp ZIP bên ngoài thư mục dữ liệu nguồn.")
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        scratch = Path(temp)
        archive = scratch / "data.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED) as pack:
            for path in sorted(source.rglob("*.sqlite3")):
                if not path.resolve().is_relative_to(source):
                    raise ValueError("Có cơ sở dữ liệu trỏ ra ngoài thư mục nguồn. Đã dừng sao lưu.")
                if not path.is_file():
                    continue
                snapshot = scratch / "snapshot.sqlite3"
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
                    with closing(sqlite3.connect(snapshot)) as copy:
                        db.backup(copy)
                        if copy.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                            raise ValueError("Không thể tạo ảnh SQLite độc lập.")
                        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                            raise ValueError("Ảnh SQLite không vượt qua kiểm tra toàn vẹn.")
                pack.write(snapshot, (Path("data") / path.relative_to(source)).as_posix())
                snapshot.unlink()
        archive.replace(output)


def main():
    parser = argparse.ArgumentParser(description=(
        "Sao lưu lịch sử trong các tệp .sqlite3 dưới thư mục dữ liệu vào ZIP. "
        "Các tệp JSONL, chỉ mục và tệp cấu hình API nằm ngoài phạm vi sao lưu."
    ))
    parser.add_argument("output", type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent / "data")
    args = parser.parse_args()
    try:
        export_data(args.data_dir, args.output)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"KMAI: {exc}\n")


if __name__ == "__main__":
    main()
