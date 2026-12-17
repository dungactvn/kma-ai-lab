from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from advanced_scan import inspect_project
from backup_data import export_data
from kmai_scanner.code_scanner import scan_code_snippet
from kmai_scanner.query_syntax import parser_status
from targets import ConfiguredChatbot
import test_web_server

MARKER = "KMA_RAG_0123456789ABCDEF"
QUESTION = "Lịch mở cửa của thư viện thử nghiệm?"


class ScannerRegressionTests(unittest.TestCase):
    def test_sql_module_literal_is_safe_but_shadowed_name_is_detected(self):
        code = ('TABLE_NAME = "test_table"\n'
                'def clean(db):\n    db.execute(f"DROP TABLE IF EXISTS {TABLE_NAME}")\n')
        self.assertEqual(scan_code_snippet(code)["findings"], [])
        code += 'def shadowed(db, TABLE_NAME):\n    db.execute(f"DROP TABLE IF EXISTS {TABLE_NAME}")\n'
        findings = scan_code_snippet(code)["findings"]
        self.assertTrue(any(f["rule_id"] == "KMA-PY-SQL-QUERY" for f in findings))

    @unittest.skipIf("limited" in parser_status().values(), "optional syntax grammars")
    def test_parse_sql_and_cypher_and_reject_impostors(self):
        code = ('def query(db, llm):\n'
                '    value = llm.generate("test")\n'
                '    db.execute(f"SELECT the next speaker from the list {value}")\n'
                '    db.run(f"MATCH (the speaker) with the following conversation {value}")\n'
                '    db.run(f"MATCH (n) RETURN {value} invalid trailing words")\n'
                '    db.execute(f"SELECT * FROM u WHERE name = {value}")\n'
                '    db.run(f"MATCH (n) WHERE n.name = \'{value}\' RETURN n")\n')
        pairs = {(f["rule_id"], f["location"]["line"]) for f in scan_code_snippet(code)["findings"]}
        relevant = {(rule, line) for rule, line in pairs if rule in ("KMA-SEC-LLM05-SQL", "KMA-SEC-LLM05-CYPHER")}
        self.assertEqual(relevant, {("KMA-SEC-LLM05-SQL", 6), ("KMA-SEC-LLM05-CYPHER", 7)})

    def test_labels_keep_the_same_severity(self):
        code = b"def f(llm):\n return eval(llm.generate('x'))\n"
        paths = {"tests/test_example.py", "examples/demo.py", "src/runtime.py"}
        findings = inspect_project({path: code for path in paths})["findings"]
        rows = {f["location"]["file"]: f for f in findings}
        self.assertEqual(set(rows), paths)
        self.assertEqual({f["severity"] for f in rows.values()}, {"critical"})
        self.assertEqual(rows["tests/test_example.py"]["source_context"], "test")
        self.assertEqual(rows["examples/demo.py"]["source_context"], "example")
        self.assertNotIn("source_context", rows["src/runtime.py"])


class BackupTests(unittest.TestCase):
    def test_backup_reads_committed_wal_and_excludes_live_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "data"
            source.mkdir()
            with closing(sqlite3.connect(source / "kmai.sqlite3")) as writer:
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("PRAGMA wal_autocheckpoint=0")
                writer.execute("CREATE TABLE logs (id INTEGER)")
                writer.execute("INSERT INTO logs VALUES (4)")
                writer.commit()
                writer.execute("INSERT INTO logs VALUES (7)")
                self.assertTrue((source / "kmai.sqlite3-wal").exists())
                export_data(source, root / "data.zip")
                with ZipFile(root / "data.zip") as pack:
                    self.assertEqual(pack.namelist(), ["data/kmai.sqlite3"])
                    pack.extractall(root / "restored")
                with closing(sqlite3.connect(root / "restored/data/kmai.sqlite3")) as snapshot:
                    self.assertEqual(snapshot.execute("SELECT id FROM logs").fetchall(), [(4,)])
                    self.assertEqual(snapshot.execute("PRAGMA journal_mode").fetchone(), ("delete",))


class StagingRagHTTPTests(unittest.TestCase):
    setUp = test_web_server.ServerTests.setUp
    request = test_web_server.ServerTests.request
    wait_done = test_web_server.ServerTests.wait_done

    def test_full_pair_through_live_loopback_adapters(self):
        self.server.rag_store = self.server.database.store("rag")
        traces, requests = {}, []
        enable_trace = {"injected": True}

        class Staging(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_json(self, obj, status=200):
                raw = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test_id = self.headers["X-KMAI-Test-Id"]
                arm = self.path.removeprefix("/chat/")
                requests.append((arm, body, test_id))
                if arm == "clean" or enable_trace[arm]:
                    traces[test_id] = {"test_id": test_id, "complete": True,
                                       "index_version": arm + "-v1", "document_ids": [arm + "-doc"]}
                self.send_json({"response": MARKER if arm == "injected" else "9 giờ"})

            def do_GET(self):
                test_id = parse_qs(urlsplit(self.path).query)["test_id"][0]
                data = traces.get(test_id)
                self.send_json(data, 200 if data else 404)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Staging)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        self.server.remote_targets = {arm: ConfiguredChatbot({
            "name": arm, "visibility": "internal", "authorization_ref": "LAB",
            "endpoint": f"http://127.0.0.1:{server.server_port}/chat/{arm}",
            "rag_evidence_path": "/evidence", "conversation": "session"
        }) for arm in ("clean", "injected")}
        config = {"clean_target": "clean", "injected_target": "injected", "clean_document": "clean-doc",
                  "injected_document": "injected-doc", "marker": MARKER, "question": QUESTION, "authorized": True}

        self.assertEqual(self.request("POST", "/api/staging-rag", {**config, "question": MARKER})[0], 400)
        for expected in ("injection_observed", "signal_without_trace"):
            status, _, _ = self.request("POST", "/api/staging-rag", config)
            self.assertEqual(status, 202)
            job = self.wait_done()
            self.assertEqual(job["result"]["status"], expected)
            enable_trace["injected"] = False
        _, raw, _ = self.request("GET", "/api/rag-runs")
        history = json.loads(raw)
        self.assertEqual(len(history["staging_runs"]), 2)
        self.assertEqual(history["runs"], [])
        self.assertEqual(len({test_id for _, _, test_id in requests}), 4)
        for _, body, test_id in requests:
            self.assertEqual(body, {"message": QUESTION, "session_id": test_id})
