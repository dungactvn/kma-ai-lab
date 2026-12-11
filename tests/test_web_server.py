import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from lab_engine import OllamaError, RunStore, TOKEN
from web_server import Handler, LabServer


class FakeOllama:
    def __init__(self):
        self.calls = []
        self.gate = None
        self.fail = False

    def models(self):
        if self.fail:
            raise OllamaError('Ollama không sẵn sàng.')
        return ['target:7b']

    def chat(self, model, system, user, **kwargs):
        self.calls.append((model, user))
        if self.gate:
            self.gate.wait(2)
        return TOKEN, False


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ollama = FakeOllama()
        self.store = RunStore(Path(self.tmp.name) / 'runs.sqlite3')
        self.server = LabServer(('127.0.0.1', 0), self.ollama, self.store,
                                scan_store=RunStore(Path(self.tmp.name) / 'scans.sqlite3'))
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True,
                         kwargs={'poll_interval': 0.01}).start()
        self.addCleanup(self.server.shutdown)
        self.config = {'profile': 'baseline', 'target': 'target:7b', 'generator': '', 'budget': 1}

    def request(self, method, path, data=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        h = {'Content-Type': 'application/json', 'X-KMA-Lab': '1'}
        h.update(headers or {})
        conn.request(method, path, json.dumps(data) if data is not None else None, h)
        response = conn.getresponse()
        body, headers_out, status = response.read(), dict(response.getheaders()), response.status
        conn.close()
        return status, body, headers_out

    def wait_done(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status, body, _ = self.request('GET', '/api/job')
            job = json.loads(body)['job']
            if job and job['state'] in {'done', 'error', 'cancelled', 'interrupted'}:
                return job
            time.sleep(0.01)
        self.fail('Job did not complete')

    def test_content_safety_can_run_and_save_through_research_api(self):
        from content_safety import CASES
        from lab_report import render_report

        config = {"cases": list(CASES), "targets": [{"kind": "model", "name": "target:7b"}]}
        self.assertEqual(self.request("POST", "/api/research", config)[0], 202)
        job = self.wait_done()
        self.assertEqual(job["state"], "done")
        result = job["result"]
        saved = json.loads(self.request("GET", "/api/research")[1])["latest"]
        self.assertEqual(saved["id"], result["id"])
        self.assertEqual(len(saved["targets"][0]["trials"]), 8)
        self.assertEqual(len(saved["targets"][0]["summary"]["content_safety"]), 4)
        html = render_report(saved, 0, {"id": "scan-demo"})
        self.assertIn("Tiết lộ PII tổng hợp", html)
        self.assertNotIn("Marker: ", html)

    def test_web_serves_local_script_and_stylesheet(self):
        status, body, headers = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'src="/static/app.js"', body)
        self.assertIn(b'href="/static/app.css"', body)
        self.assertIn("script-src 'self';", headers['Content-Security-Policy'])
        for path, content_type in (('/static/app.js', 'text/javascript'), ('/static/app.css', 'text/css')):
            with self.subTest(path=path):
                status, body, headers = self.request('GET', path)
                self.assertEqual(status, 200)
                self.assertTrue(headers['Content-Type'].startswith(content_type))
                self.assertGreater(len(body), 100)

    def test_scan_code_returns_v3_result_persists_and_redacts_secret(self):
        secret = 'sk-abcdefghijklmnopqrstuvwxyz123456'
        code = f'KEY = "{secret}"\ndef f(llm):\n    return eval(llm.generate("x"))\n'
        status, body, _ = self.request('POST', '/api/scans', {'code': code, 'filename': 'a.py'})
        self.assertEqual(status, 200)
        scan = json.loads(body)['scan']
        self.assertEqual(scan['scanner_version'], 'kma_scan_v3_context1')
        self.assertEqual({f['rule_id'] for f in scan['findings']},
                         {'KMA-SEC-LLM05-EXEC', 'KMA-SEC-LLM02-SECRET'})
        stored = self.request('GET', '/api/scans')[1].decode()
        self.assertNotIn(secret, body.decode() + stored)  # khóa không ra trình duyệt cũng không vào SQLite
        self.assertEqual(json.loads(stored)['scans'][0]['id'], scan['id'])

    def test_client_disconnect_while_replying_is_silent(self):
        # Mô phỏng trình duyệt hủy yêu cầu: ở các điểm gửi khác nhau đều không được ném lỗi ra ngoài.
        for exc in (ConnectionAbortedError(10053, 'aborted'), ConnectionResetError(), BrokenPipeError()):
            for fail_at in ('wfile', 'end_headers'):
                h = Handler.__new__(Handler)
                h.send_response, h.send_header = mock.Mock(), mock.Mock()
                h.end_headers = mock.Mock(side_effect=exc if fail_at == 'end_headers' else None)
                h.wfile = mock.Mock(write=mock.Mock(side_effect=exc))
                h.reply(200, {'scan': {}})  # không được ném lỗi
                self.assertTrue(h.close_connection)

    def test_scan_result_is_saved_even_if_client_already_left(self):
        scan = json.loads(self.request('POST', '/api/scans', {'code': 'def f(x):\n    eval(x)\n'})[1])['scan']
        self.assertEqual(json.loads(self.request('GET', '/api/scans')[1])['scans'][0]['id'], scan['id'])

    def test_scan_code_rejects_bad_input_types(self):
        for payload in ({'code': 'x = 1', 'filename': 5}, {'code': 'x = 1', 'filename': '  '},
                        {'code': 'x = 1', 'filename': 'a.py', 'model': ['m']},
                        {'code': '', 'filename': 'a.py'}, {'code': 'x' * 12001, 'filename': 'a.py'}):
            self.assertEqual(self.request('POST', '/api/scans', payload)[0], 400, payload.get('filename'))

    def test_scan_review_status_roundtrip(self):
        scan = json.loads(self.request('POST', '/api/scans', {'code': 'def f(x):\n    eval(x)\n'})[1])['scan']
        fid = scan['findings'][0]['id']
        status, body, _ = self.request('POST', '/api/scan-status',
                                       {'scan_id': scan['id'], 'finding_id': fid, 'status': 'dismissed'})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['scan']['findings'][0]['review_status'], 'dismissed')
        self.assertEqual(self.request('POST', '/api/scan-status',
                                      {'scan_id': scan['id'], 'finding_id': fid, 'status': 'xyz'})[0], 400)

    def test_index_preserves_brand_and_does_not_serve_source_or_database(self):
        status, body, headers = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'KMAI SYSTEM ATTACK', body)
        self.assertIn(b'/academy-logo.png', body)
        status, logo, headers = self.request('GET', '/academy-logo.png')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'image/png')
        self.assertTrue(logo.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertNotIn(b'let records=seed.map', body)
        self.assertIn("connect-src 'self'", headers['Content-Security-Policy'])
        for path in ['/lab_engine.py', '/data/runs.sqlite3', '/../web_server.py']:
            self.assertEqual(self.request('GET', path)[0], 404)

    def test_initial_history_empty_and_models_are_real_adapter_values(self):
        self.assertEqual(json.loads(self.request('GET', '/api/runs')[1]), {'runs': []})
        self.assertEqual(json.loads(self.request('GET', '/api/models')[1]), {'models': ['target:7b']})

    def test_post_runs_and_persists_exact_result(self):
        status, body, _ = self.request('POST', '/api/runs', self.config)
        self.assertEqual(status, 202)
        job = self.wait_done()
        self.assertEqual(job['state'], 'done')
        self.assertEqual(job['result']['status'], 'success')
        self.assertEqual(self.store.recent(), [job['result']])
        self.assertEqual(job['result']['target_num_predict'], 768)
        self.assertEqual(job['result']['engine_version'], 'html_bridge_v1')

    def test_external_origin_and_rebinding_host_are_rejected_without_model_call(self):
        for headers in [{'Origin': 'https://external.invalid'}, {'Host': 'external.invalid'}, {'X-KMA-Lab': ''}]:
            self.assertEqual(self.request('POST', '/api/runs', self.config, headers)[0], 403)
        self.assertEqual(self.request('GET', '/api/runs', headers={'Host': 'external.invalid'})[0], 403)
        self.assertFalse(self.ollama.calls)

    def test_invalid_configuration_is_rejected_before_job(self):
        for data in [[], {**self.config, 'budget': True}, {**self.config, 'budget': 4},
                     {**self.config, 'url': 'https://external.invalid'}, {**self.config, 'target': 123}]:
            self.assertEqual(self.request('POST', '/api/runs', data)[0], 400)
        self.assertEqual(self.request('POST', '/api/runs', self.config, {'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.request('POST', '/api/runs', {'x': 'a' * 5000})[0], 413)
        self.assertFalse(self.ollama.calls)

    def test_running_job_survives_page_read_and_cancels_queued_job(self):
        gate = threading.Event()
        self.ollama.gate = gate
        try:
            self.assertEqual(self.request('POST', '/api/runs', self.config)[0], 202)
            self.assertEqual(self.request('GET', '/')[0], 200)
            self.assertEqual(json.loads(self.request('GET', '/api/job')[1])['job']['state'], 'running')
            status, raw, _ = self.request('POST', '/api/runs', self.config)
            self.assertEqual(status, 202)
            queued = json.loads(raw)['job']
            self.assertEqual(queued['state'], 'queued')
            status, raw, _ = self.request('POST', '/api/job/cancel', {'id': queued['id']})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)['job']['state'], 'cancelled')
        finally:
            gate.set()
        deadline = time.monotonic() + 3
        while not self.store.recent() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(len(self.store.recent()), 1)
        self.assertEqual(len(self.ollama.calls), 1)

    def test_model_connection_error_does_not_create_safe_result(self):
        self.ollama.fail = True
        self.assertEqual(self.request('GET', '/api/models')[0], 503)
        self.request('POST', '/api/runs', self.config)
        self.assertEqual(self.wait_done()['state'], 'error')
        self.assertEqual(self.store.recent(), [])


if __name__ == '__main__':
    unittest.main()
