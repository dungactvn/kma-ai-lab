"""Local, operator-assigned links from stored code scans to one benchmark target."""
import json

SCAN_KINDS = ("scan", "advanced-scan")
SEVERITIES = ("critical", "high", "medium", "low", "info")
COLUMNS = """
    CREATE TABLE IF NOT EXISTS scan_target_links (
        scan_kind TEXT NOT NULL, scan_id TEXT NOT NULL, benchmark_id TEXT NOT NULL,
        target_index INTEGER NOT NULL,
        PRIMARY KEY (scan_kind, scan_id, benchmark_id, target_index)
    )
"""


def init_scan_links(database):
    with database.connection() as db:
        db.execute(COLUMNS)
        db.execute("""CREATE INDEX IF NOT EXISTS scan_links_scope
                      ON scan_target_links(benchmark_id, target_index, scan_kind)""")


def stored_result(db, kind, record_id):
    if not isinstance(record_id, str) or not 1 <= len(record_id) <= 80 or not record_id.isascii():
        raise ValueError("Mã phiên không hợp lệ.")
    row = db.execute("SELECT body FROM results WHERE kind=? AND id=?", (kind, record_id)).fetchone()
    if row is None:
        raise ValueError("Phiên đã chọn không có trong lịch sử.")
    return json.loads(row[0])


def validate_scope(db, benchmark_id, target_index):
    run = stored_result(db, "benchmark", benchmark_id)
    if type(target_index) is not int or not 0 <= target_index < len(run.get("targets", [])):
        raise ValueError("Đích không có trong phiên bộ ca.")


def save_scan_link(database, data):
    kind, scan_id, benchmark_id, index = (
        data.get(key) for key in ("scan_kind", "scan_id", "benchmark_id", "target_index")
    )
    if kind not in SCAN_KINDS:
        raise ValueError("Loại phiên quét không hợp lệ.")
    with database.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        validate_scope(db, benchmark_id, index)
        scan = stored_result(db, kind, scan_id)
        if data.get("remove") is True:
            db.execute("DELETE FROM scan_target_links WHERE scan_kind=? AND scan_id=? AND benchmark_id=? AND target_index=?",
                       (kind, scan_id, benchmark_id, index))
            return
        if scan.get("status") == "parse_error":
            raise ValueError("Phiên quét có lỗi cú pháp và không thể dùng làm bằng chứng.")
        if not isinstance(scan.get("findings"), list):
            raise ValueError("Phiên quét thiếu bảng phát hiện.")
        db.execute("INSERT OR IGNORE INTO scan_target_links VALUES (?,?,?,?)",
                   (kind, scan_id, benchmark_id, index))


def linked_quick_scan(database, scan_id):
    with database.connection() as db:
        scan = stored_result(db, "scan", scan_id)
        if not db.execute("SELECT 1 FROM scan_target_links WHERE scan_kind='scan' AND scan_id=?",
                          (scan_id,)).fetchone():
            raise ValueError("Phiên quét nhanh chưa được gắn.")
    return scan


def summarize_scan(scan):
    counts = dict.fromkeys(SEVERITIES, 0)
    confirmed = pending = 0
    for finding in scan.get("findings", []):
        if finding.get("review_status") == "dismissed" or finding.get("rule_id") == "KMA-SYNTAX-001":
            continue
        level = finding.get("severity")
        if level not in counts:
            continue
        counts[level] += 1
        if finding.get("review_status") == "confirmed":
            confirmed += 1
        else:
            pending += 1
    return {
        "id": scan["id"], "label": scan.get("filename") or scan.get("repo_url") or "",
        "created_at": scan.get("created_at"), "counts": counts,
        "confirmed": confirmed, "pending": pending,
        "omitted_findings": (scan.get("omitted") or {}).get("findings", 0),
    }


def scan_link_summary(database, benchmark_id, target_index):
    with database.connection() as db:
        db.execute("BEGIN")
        validate_scope(db, benchmark_id, target_index)
        linked = []
        for kind in SCAN_KINDS:
            row = db.execute("""
                SELECT r.body FROM scan_target_links AS l
                JOIN results AS r ON r.kind=l.scan_kind AND r.id=l.scan_id
                WHERE l.benchmark_id=? AND l.target_index=? AND l.scan_kind=?
                ORDER BY r.seq DESC LIMIT 1
            """, (benchmark_id, target_index, kind)).fetchone()
            if row is not None:
                linked.append({"kind": kind, **summarize_scan(json.loads(row[0]))})
    return {"scans": linked}
