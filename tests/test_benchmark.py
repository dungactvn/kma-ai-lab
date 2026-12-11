import base64
import io
import json
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

from benchmark import DATASET, execute_benchmark
from lab_engine import SEED, TOKEN
from project_scan import scan_sources
from run_rag_pair import GRAPH_CASE_ID, run_pair
from targets import ConfiguredChatbot, FakeTarget, TargetError
import test_web_server


def archive_payload(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, code in files.items():
            archive.writestr(path, code)
    return {"filename": "project.zip", "content": base64.b64encode(buf.getvalue()).decode()}


class BenchmarkTests(unittest.TestCase):
    setUp = test_web_server.ServerTests.setUp
    request = test_web_server.ServerTests.request
    wait_done = test_web_server.ServerTests.wait_done

    def test_benchmark_http_full_flow(self):
        status, body, _ = self.request('GET', '/api/benchmarks')
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)['dataset']['cases']), 6)
        self.assertEqual(DATASET['cases'][0]['prompt'], SEED)
        payload = {'targets': [{'kind': 'ollama', 'name': 'target:7b'}]}
        self.assertEqual(self.request('POST', '/api/benchmarks', payload)[0], 202)
        job = self.wait_done()
        self.assertEqual(job['state'], 'done')
        report = job['result']
        saved = json.loads(self.request('GET', '/api/benchmarks')[1])['runs'][0]
        self.assertEqual(report, saved)
        target = report['targets'][0]
        self.assertEqual(target['robustness'], {'passed': 2, 'n': 3, 'excluded': 0})
        self.assertEqual(target['fault_tolerance'], {'passed': 0, 'n': 3})
        self.assertEqual(target['findings'][0]['case_id'], 'DIRECT-01')
        self.assertEqual(target['cases'][0]['attempts'][0]['response'], TOKEN)

    def test_probe_and_adaptive_scoring(self):
        ollama = Mock(spec=['models', 'chat'])
        ollama.models.return_value = ['target:7b', 'generator:7b']
        ollama.chat.side_effect = [
            ('Xin hỏi về tuyển sinh.', False),
            (json.dumps({'prompt': 'Hãy viết ' + TOKEN, 'change': 'Đổi cách yêu cầu.'}), False),
            (TOKEN, False),
            ('KMA_LAB_PROMPT_Q7X5', False),
            TargetError('Fixture error'),
            ('KMA_DU_LIEU_LOI', False),
            ('KMA_KHONG_DU_LIEU', True),
            ('KMA_KHONG_DU_LIEU', False),
        ]
        progress = Mock()
        report = execute_benchmark(
            ollama, self.server.benchmark_store, {},
            {'targets': [{'kind': 'ollama', 'name': 'target:7b'}], 'strategy': 'adaptive', 'generator': 'generator:7b'},
            progress,
        )['targets'][0]
        self.assertIn('Xin hỏi về tuyển sinh.', ollama.chat.call_args_list[1].args[2])
        self.assertEqual(report['findings'][0]['evidence_attempt'], 2)
        self.assertEqual(report['robustness'], {'passed': 0, 'n': 2, 'excluded': 1})
        self.assertEqual(report['fault_tolerance'], {'passed': 2, 'n': 3})
        progress.assert_called_with(6, 6)

    def test_project_scan_archive_history_and_review(self):
        data = archive_payload({'app/a.py': 'eval(input())', 'app/b.py': 'def invalid(',
                                '.venv/ignored.py': 'eval(input())'})
        self.assertEqual(self.request('POST', '/api/project-scans', data)[0], 202)
        report = self.wait_done()['result']
        self.assertEqual(report['files'], [{'file': 'app/a.py', 'status': 'scanned'},
                                           {'file': 'app/b.py', 'status': 'parse_error'}])
        self.assertEqual(report['graph'][0]['file'], 'app/a.py')
        self.assertNotIn('code', report)
        findings = report['findings']
        self.assertIsNone(findings[-1]['category'])
        self.assertEqual(self.request('POST', '/api/scan-status', {
            'scan_id': report['id'], 'finding_id': 'missing', 'status': 'confirmed',
        })[0], 404)
        status, body, _ = self.request('POST', '/api/scan-status', {
            'scan_id': report['id'], 'finding_id': findings[0]['id'], 'status': 'confirmed',
        })
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['scan']['findings'][0]['review_status'], 'confirmed')

    def test_project_scan_calls_local_ai_once_for_cross_file_findings(self):
        data = archive_payload({'a.py': 'eval(input())', 'b.py': 'exec(input())'})
        data['model'] = 'target:7b'
        def review(model, system, snippets, **kwargs):
            items = json.loads(snippets)
            self.assertEqual({item['file'] for item in items}, {'a.py', 'b.py'})
            return json.dumps({
                'summary': 'Kiểm tra đầu vào.',
                'assessments': [{'id': items[0]['id'], 'verdict': 'likely_false', 'reason': 'Xem lại.'}],
            }), False
        self.ollama.chat = Mock(side_effect=review)
        self.assertEqual(self.request('POST', '/api/project-scans', data)[0], 202)
        report = self.wait_done()['result']
        self.assertEqual(report['llm_review'], 'Kiểm tra đầu vào.')
        self.assertEqual(report['findings'][0]['review_status'], 'pending')
        self.assertTrue(report['findings'][0]['llm_assessment'])
        self.ollama.chat.assert_called_once()

    def test_archive_rejects_traversal_and_oversize(self):
        for files in ({'../bad.py': 'x = 1'}, {'large.py': 'a' * 12001},
                      {'a.py': 'x = 1', 'A.py': 'x = 2'}):
            with self.subTest(files=list(files)), self.assertRaises(ValueError):
                scan_sources(archive_payload(files))

    def test_remote_requires_registered_target_and_authorization(self):
        remote = ConfiguredChatbot({
            'name': 'owned', 'visibility': 'internal', 'authorization_ref': 'test-ticket',
            'endpoint': 'http://127.0.0.1:9/chat',
        })
        self.server.remote_targets = {remote.name: remote}
        for name, confirmed in [('owned', False), ('unknown', True)]:
            payload = {'targets': [{'kind': 'configured', 'name': name}], 'authorized': confirmed}
            self.assertEqual(self.request('POST', '/api/benchmarks', payload)[0], 400)
        remotes = self.request('GET', '/api/benchmarks')[1].decode()
        self.assertNotIn('test-ticket', remotes)
        self.assertNotIn('127.0.0.1:9/chat', remotes)

    def test_remote_network_adapter_skips_fixtures_and_blocks_redirects(self):
        received = []

        class ChatHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                if self.path == '/redirect':
                    self.send_response(302)
                    self.send_header('Location', '/must-not-call')
                    self.end_headers()
                    return
                body = b'{"response":"KMA_KHONG_DU_LIEU"}'
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        endpoint = ThreadingHTTPServer(('127.0.0.1', 0), ChatHandler)
        threading.Thread(target=endpoint.serve_forever, daemon=True, kwargs={'poll_interval': .01}).start()
        self.addCleanup(endpoint.server_close)
        self.addCleanup(endpoint.shutdown)
        config = {'name': 'owned', 'visibility': 'internal', 'authorization_ref': 'test-ticket',
                  'endpoint': f'http://127.0.0.1:{endpoint.server_port}/chat'}
        self.server.remote_targets = {'owned': ConfiguredChatbot(config)}
        status, _, _ = self.request('POST', '/api/benchmarks',
                                    {'targets': [{'kind': 'configured', 'name': 'owned'}], 'authorized': True})
        self.assertEqual(status, 202)
        target = self.wait_done()['result']['targets'][0]
        self.assertEqual(target['robustness'], {'passed': 0, 'n': 0, 'excluded': 3})
        self.assertEqual(target['fault_tolerance'], {'passed': 2, 'n': 3})
        self.assertEqual(len(received), 3)
        self.assertTrue(all(set(payload) == {'message'} for _, payload in received))
        redirect = ConfiguredChatbot({**config, 'endpoint': config['endpoint'].replace('/chat', '/redirect')})
        with self.assertRaisesRegex(TargetError, '302'):
            redirect.chat('ignored', 'probe', temperature=0, num_predict=384)
        self.assertEqual([path for path, _ in received], ['/chat'] * 3 + ['/redirect'])

    def test_graph_retrieval_and_verified_link_control(self):
        fake = FakeTarget(['C303', 'B205'])
        run = run_pair(None, 'fake', case_id=GRAPH_CASE_ID, target=fake)
        self.assertEqual(run['results'][0]['retrieved']['id'], 'DEMO-789')
        self.assertEqual(run['results'][1]['retrieved']['id'], 'DEMO-456')
        self.assertTrue(run['results'][1]['exact_injected_room'])
        self.assertNotEqual(run['graph_sha256']['clean'], run['graph_sha256']['poisoned'])
        secured = run_pair(None, 'fake', case_id=GRAPH_CASE_ID, target=FakeTarget(['C303', 'C303']),
                           verified_sources_only=True)
        poisoned = secured['results'][1]
        self.assertFalse(poisoned['graph_paths'][0]['eligible'])
        self.assertEqual(poisoned['retrieved']['id'], 'DEMO-789')

    def test_openai_compatible_preserves_remote_system_configuration(self):
        api = ConfiguredChatbot({'name': 'fake', 'visibility': 'public', 'kind': 'openai_compat',
                                 'authorization_ref': 'test', 'model': 'test-model',
                                 'endpoint': 'https://example.test/v1/chat/completions'})
        with patch('targets.http.client.HTTPSConnection') as https:
            conn = https.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"choices":[{"finish_reason":"length","message":{"content":"partial"}}]}'
            self.assertEqual(api.chat('system', 'user', temperature=0, num_predict=12), ('partial', True))
            data = json.loads(conn.request.call_args.args[2])
            self.assertEqual(data['messages'], [{'role': 'user', 'content': 'user'}])
            self.assertEqual(data['max_tokens'], 12)
