"""Unified local SQLite storage with a one-time transactional legacy import."""
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from job_control import checkpoint

LEGACY_FILES = {
    "direct": "runs.sqlite3", "custom": "custom_runs.sqlite3", "rag": "rag_runs.sqlite3",
    "benchmark": "benchmarks.sqlite3", "scan": "code_scans.sqlite3",
    "advanced-scan": "advanced_scans.sqlite3", "research": "research.sqlite3",
}


class LabDatabase:
    def __init__(self, directory):
        directory = Path(directory).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "kmai.sqlite3"
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS results (
                seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, id TEXT NOT NULL,
                body TEXT NOT NULL, UNIQUE (kind, id))""")
            db.execute("CREATE INDEX IF NOT EXISTS results_kind_seq ON results(kind, seq DESC)")
            db.execute("CREATE TABLE IF NOT EXISTS imported_legacy (kind TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE IF NOT EXISTS job_status (
                seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
                state TEXT NOT NULL, done INTEGER, total INTEGER)""")
            for kind, filename in LEGACY_FILES.items():
                source = directory / filename
                if not source.is_file():
                    source = directory / "legacy" / filename
                if not source.is_file() or db.execute(
                    "SELECT 1 FROM imported_legacy WHERE kind=?", (kind,)
                ).fetchone():
                    continue
                try:
                    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=10)) as old:
                        rows = old.execute("SELECT id, body FROM runs ORDER BY rowid")
                        db.executemany("INSERT OR IGNORE INTO results(kind, id, body) VALUES (?, ?, ?)",
                                       ((kind, record_id, body) for record_id, body in rows))
                    db.execute("INSERT INTO imported_legacy VALUES (?)", (kind,))
                except sqlite3.Error:
                    raise ValueError(f"Không chuyển được lịch sử từ {filename}.") from None

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            yield db

    def store(self, kind):
        if kind not in LEGACY_FILES and kind not in {"assessment", "generated-code", "staging-retest", "staging-rag"}:
            raise ValueError("Loại kết quả không hợp lệ.")
        return ResultStore(self, kind)

    def recover_jobs(self):
        with self.connection() as db:
            db.execute("""UPDATE job_status SET state='interrupted'
                          WHERE state IN ('queued','running','cancelling')""")
            rows = db.execute("SELECT id,kind,state,done,total FROM job_status ORDER BY seq DESC LIMIT 24").fetchall()
        jobs = {}
        for job_id, kind, state, done, total in reversed(rows):
            job = {"id": job_id, "kind": kind, "state": state}
            if total is not None:
                job["progress"] = {"done": done, "total": total}
            jobs[job_id] = job
        return jobs

    def save_job_status(self, job):
        progress = job.get("progress", {})
        with self.connection() as db:
            db.execute("""INSERT INTO job_status(id,kind,state,done,total) VALUES (?,?,?,?,?)
                          ON CONFLICT(id) DO UPDATE SET state=excluded.state,done=excluded.done,total=excluded.total""",
                       (job["id"], job["kind"], job["state"], progress.get("done"), progress.get("total")))
            db.execute("""DELETE FROM job_status WHERE seq NOT IN (SELECT seq FROM job_status ORDER BY seq DESC LIMIT 24)
                          AND state NOT IN ('queued','running','cancelling')""")

    def report_inputs(self, refs):
        with self.connection() as db:
            db.execute("BEGIN")
            result = {}
            for kind, record_id in refs.items():
                row = db.execute("SELECT body FROM results WHERE kind=? AND id=?", (kind, record_id)).fetchone()
                if row is None:
                    raise ValueError("Một phiên đã chọn không có trong lịch sử.")
                result[kind] = json.loads(row[0])
            return result


class ResultStore:
    def __init__(self, database, kind):
        self.database = database
        self.path = database.path
        self.kind = kind

    def save(self, result):
        checkpoint()
        with self.database.connection() as db:
            db.execute("""INSERT INTO results(kind,id,body) VALUES (?,?,?)
                          ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body""",
                       (self.kind, result["id"], json.dumps(result)))

    def get(self, record_id):
        with self.database.connection() as db:
            row = db.execute("SELECT body FROM results WHERE kind=? AND id=?", (self.kind, record_id)).fetchone()
            return json.loads(row[0]) if row else None

    def recent(self, limit=20):
        with self.database.connection() as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT body FROM results WHERE kind=? ORDER BY seq DESC LIMIT ?", (self.kind, limit)
            )]
