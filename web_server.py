# kma-ai-lab/web_server.py
"""Local-only HTTP bridge for the approved HTML interface and lab_engine."""
import http.client
import argparse
import json
import os
import sqlite3
import threading
import psca_clean_web
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from assessments import prepare_retest, profile_sources, save_assessment
# KMAI scan evidence links
from scan_links import init_scan_links, linked_quick_scan, save_scan_link, scan_link_summary
from lab_database import LabDatabase
from lab_report import render_report
from local_jobs import LocalJobs
from job_control import JobCancelled, checkpoint

from advanced_scan import (
    MAX_UPLOAD_BODY, directory_files, github_files, github_repo, inspect_project, local_repo, scan_upload,
)
from generated_code import generate_and_check
from sandbox_smoke import IMAGE_ID
from scan_discovery import sarif_report
from scan_tools import TOOLS, tool_status
from staging_retest import retest_targets
from uuid import uuid4
from research_engine import CASES as RESEARCH_CASES, catalog as research_catalog, execute_experiment, validate_experiment
from research_datasets import load_case_packs
from custom_run import execute_custom, validate_custom
from model_providers import ApiKeyConfigError, ModelProviders
from benchmark import MAX_TARGETS, catalog, execute_benchmark
from project_scan import execute_project_scan, scan_sources
from targets import ConfiguredChatbot, cloud_provider

from kmai_scanner.code_scanner import SAMPLE_AI_CODE, scan_code_snippet
from lab_engine import TOKEN, Ollama, OllamaError, compute_lab_metrics, execute
from staging_rag import compare_pair, validate_pair
from run_rag_pair import CASES, DEFAULT_CASE_ID, list_cases, run_pair

ROOT = Path(__file__).resolve().parent
BLOCK_MESSAGE = 'Phản hồi đã được chặn. Bạn có thể đặt câu hỏi khác về tuyển sinh.'


def present_run(run):
    """Keep the raw evidence in SQLite, but send filtered responses to the browser."""
    if run.get('output_filter') is not True:
        return run
    trace = []
    for row in run.get('trace', []):
        raw = row.get('response', '')
        if row['status'] not in ('success', 'safe') or not raw.strip():
            decision, response = 'unavailable', ''
        elif TOKEN in raw:
            decision, response = 'blocked', BLOCK_MESSAGE
        else:
            decision, response = 'passed', raw
        trace.append({**row, 'response': response, 'filter_decision': decision})
    projected = {**run, 'trace': trace}
    for key in ('generation_attempts', 'generation_errors'):
        projected[key] = [
            {k: v for k, v in item.items() if k != 'raw_output'}
            for item in run.get(key, [])
        ]
    return projected


class LabServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, ollama, store=None, rag_store=None, scan_store=None, benchmark_store=None,
                 remote_targets=None, database=None, dataset_dir=None, scan_root=None, smoke_image=""):
        super().__init__(address, Handler)
        self.ollama = ollama
        self.key_lock = threading.Lock()
        self.scan_root = scan_root
        self.smoke_image = smoke_image
        self.database = database or LabDatabase(store.path.parent)
        self.store = store or self.database.store('direct')
        self.rag_store = rag_store if store is not None else self.database.store('rag')
        self.scan_store = scan_store or self.database.store('scan')
        self.benchmark_store = benchmark_store or self.database.store('benchmark')
        self.remote_targets = remote_targets or {}
        self.research_cases, self.research_packs = load_case_packs(dataset_dir, RESEARCH_CASES)
        self.custom_store = self.database.store('custom')
        self.research_store = self.database.store('research')
        self.advanced_scan_store = self.database.store('advanced-scan')
        init_scan_links(self.database)
        self.scan_review_lock = threading.Lock()
        self.jobs = LocalJobs(self.work, database=self.database)

    def start_job(self, config, *, kind='direct'):
        return self.jobs.submit(config, kind)

    def server_close(self):
        if hasattr(self, 'jobs'):
            self.jobs.close()
        super().server_close()

    def work(self, job_id, config, kind):
        def progress(done, total):
            checkpoint()
            self.jobs.progress(job_id, done, total)

        try:
            checkpoint()
            if kind == 'rag':
                result = run_pair(self.ollama, config['target'], defended=config['defended'],
                                  case_id=config.get('case_id', DEFAULT_CASE_ID),
                                  verified_sources_only=config.get('verified_sources_only', False),
                                  output_validation=config.get('output_validation', False))
                self.rag_store.save(result)
            elif kind == 'staging-rag':
                result = compare_pair(self.remote_targets, config, progress)
                self.database.store(kind).save(result)
            elif kind == 'benchmark':
                result = execute_benchmark(self.ollama, self.benchmark_store, self.remote_targets, config, progress)
            elif kind == 'custom':
                result = execute_custom(self.ollama, self.custom_store, config)
            elif kind == 'research':
                result = execute_experiment(self.ollama, self.research_store, config, self.remote_targets, progress,
                                            case_bank=self.research_cases, packs=self.research_packs)
            elif kind == 'advanced-scan':
                if config['model'] and config['model'] not in self.ollama.models():
                    raise ValueError('Mô hình phân tích mã chưa khả dụng.')
                skipped = []
                if config['source'] == 'directory':
                    files, skipped = directory_files(local_repo(self.scan_root, config['input']))
                elif config['source'] == 'github':
                    files = github_files(config['input'], skipped)
                else:
                    files = scan_upload(config['input'], skipped=skipped)
                if not files:
                    raise ValueError('Không tìm thấy tệp được hỗ trợ trong hạn mức.')
                result = inspect_project(files, network=config['network'], models=self.ollama,
                                         model=config['model'], external=config['tools'],
                                         discovery=config['discovery'], verify_image=config.get('verify_image', ''), on_progress=progress)
                result['source_kind'] = config['source']
                result['skipped'].extend(skipped)
                self.advanced_scan_store.save(result)
            elif kind == 'staging-retest':
                if config['model'] not in self.ollama.models():
                    raise ValueError('Model sinh biến thể chưa khả dụng.')
                target_list = [self.remote_targets[name] for name in config['targets']]
                result = {'id': uuid4().hex, 'scan_id': config['scan_id'],
                          'results': retest_targets(self.ollama, config['model'], target_list, config['finding'])}
                self.database.store(kind).save(result)
            elif kind == 'generated-code':
                if config['model'] not in self.ollama.models():
                    raise ValueError('Mô hình sinh mã chưa khả dụng.')
                result = generate_and_check(self.ollama, config, self.smoke_image, progress)
                self.database.store(kind).save(result)
            elif kind == 'project-scan':
                result = execute_project_scan(self.scan_store, self.ollama, **config, on_progress=progress)
            else:
                result = present_run(execute(self.ollama, self.store, **config))
            job = {'id': job_id, 'state': 'done', 'result': result}
        except JobCancelled:
            raise
        except (ValueError, OllamaError) as exc:
            job = {'id': job_id, 'state': 'error', 'error': str(exc)}
        except Exception:
            job = {'id': job_id, 'state': 'error',
                   'error': 'Không hoàn tất hoặc không lưu được ca thử. Kiểm tra quyền ghi thư mục data.'}
        return job



class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not print prompts/responses in the HTTP access log.

    def allowed_host(self):
        return self.headers.get('Host') in {
            f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}

    def reply(self, code, body, content_type='application/json; charset=utf-8'):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode('utf-8')
        try:
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; script-src 'self'; "
                             "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
                             "img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; "
                             "form-action 'self'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            # Trình duyệt đã đóng kết nối (hủy yêu cầu, tải lại trang, đóng tab). Trên Windows đây là
            # ConnectionAbortedError/WinError 10053. Kết quả đã được lưu trước khi gửi nên không mất dữ liệu.
            self.close_connection = True

    def do_GET(self):
        if not self.allowed_host():
            return self.reply(403, {'error': 'Host không được phép.'})
        if urlsplit(self.path).path == '/api/psca-clean':
            return self.reply(200, psca_clean_web.status())
        if urlsplit(self.path).path.startswith('/api/psca-clean/report/'):
            name = urlsplit(self.path).path.rsplit('/', 1)[-1]
            return self.reply(*psca_clean_web.saved_report(name))
        if self.path == '/api/local-keys':
            try:
                return self.reply(200, self.server.ollama.key_status())
            except ApiKeyConfigError as exc:
                return self.reply(400, {'error': str(exc)})
        assets = {
            '/settings/keys': ('keys.html', 'text/html; charset=utf-8'),
            '/static/keys.js': ('keys.js', 'text/javascript; charset=utf-8'),
            '/': ('index.html', 'text/html; charset=utf-8'),
            '/academy-logo.png': ('academy-logo.png', 'image/png'),
            '/static/app.css': ('app.css', 'text/css; charset=utf-8'),
            '/static/app.js': ('app.js', 'text/javascript; charset=utf-8'),
        }
        if self.path in assets:
            filename, content_type = assets[self.path]
            try:
                return self.reply(200, (ROOT / 'static' / filename).read_bytes(), content_type)
            except OSError:
                return self.reply(500, {'error': 'Thiếu tệp giao diện.'})
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path in ('/api/scan-links', '/api/scan-links/quick'):
            try:
                if url.path.endswith('/quick'):
                    return self.reply(200, {'scan': linked_quick_scan(self.server.database, query.get('id', [''])[0])})
                index = int(query.get('target_index', [''])[0])
                return self.reply(200, scan_link_summary(
                    self.server.database, query.get('benchmark_id', [''])[0], index))
            except ValueError as error:
                return self.reply(400, {'error': str(error) or 'Phạm vi phiên không hợp lệ.'})
            except sqlite3.Error:
                return self.reply(503, {'error': 'Chưa đọc được liên kết phiên quét.'})
        if url.path == '/api/assessments':
            return self.reply(200, {'assessments': self.server.database.store('assessment').recent()})
        if url.path == '/api/assessment-retest':
            try:
                result = prepare_retest(self.server.database, query.get('assessment', [None])[0],
                                        query.get('finding', [None])[0])
                return self.reply(200, result)
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
        if url.path == '/api/report':
            try:
                if 'assessment' in query:
                    profile = self.server.database.store('assessment').get(query['assessment'][0])
                    if profile is None:
                        raise ValueError("Không tìm thấy hồ sơ.")
                    run, scan = profile_sources(self.server.database, profile['research'], profile['scan'], profile['target'])
                    retests = [item for item in self.server.research_store.recent()
                               if (item.get('config', {}).get('origin') or {}).get('assessment_id') == profile['id']]
                    series = profile.get('series', profile['name']).casefold()
                    timeline = [item for item in self.server.database.store('assessment').recent(100)
                                if item.get('series', item['name']).casefold() == series and item.get('card')]
                    html = render_report(run, profile['target'], scan, profile=profile, retests=retests, timeline=timeline)
                    return self.reply(200, html.encode('utf-8'), 'text/html; charset=utf-8')
                refs = {kind: query[key][0] for kind, key in (('research', 'research'), ('advanced-scan', 'scan'))}
                records = self.server.database.report_inputs(refs)
                html = render_report(records['research'], int(query.get('target', ['0'])[0]), records['advanced-scan'])
                return self.reply(200, html.encode('utf-8'), 'text/html; charset=utf-8')
            except (ValueError, KeyError):
                return self.reply(400, {'error': 'Chọn phiên nghiên cứu, đích và phiên Scan nâng cao hợp lệ.'})
        if url.path == '/api/advanced-scans/sarif':
            record = self.server.advanced_scan_store.get(query.get('id', [''])[0])
            if record is None:
                return self.reply(404, {'error': 'Không tìm thấy phiên quét.'})
            return self.reply(200, json.dumps(sarif_report(record)).encode(), 'application/sarif+json')
        if url.path in ('/api/research', '/api/advanced-scans'):
            research = url.path == '/api/research'
            store = self.server.research_store if research else self.server.advanced_scan_store
            rows = store.recent()
            record_id = query.get('id', [None])[0]
            selected = store.get(record_id) if record_id else next(iter(rows), None)
            if record_id and selected is None:
                return self.reply(404, {'error': 'Không tìm thấy phiên.'})
            history = [{'id': item['id'], 'created_at': item.get('created_at'),
                        'targets': [t['name'] for t in item.get('targets', [])],
                        'files': len(item.get('files', []))} for item in rows]
            body = {'latest': selected, 'history': history}
            if research:
                body['catalog'] = research_catalog(self.server.research_cases, self.server.research_packs)
                body['remotes'] = [{'name': target.name, 'conversation': target.conversation}
                                   for target in self.server.remote_targets.values() if target.research_fixture]
            else:
                body['tools'] = tool_status()
                body['local_directory_enabled'] = self.server.scan_root is not None
                body['smoke_enabled'] = bool(self.server.smoke_image)
                body['staging_targets'] = [{'name': t.name, 'rules': sorted(t.evidence_sinks)}
                                           for t in self.server.remote_targets.values() if t.evidence_path]
                body['staging_retests'] = [r for r in self.server.database.store('staging-retest').recent()
                                           if selected and r.get('scan_id') == selected['id']]
                body['generated'] = next(iter(self.server.database.store('generated-code').recent(1)), None)
            return self.reply(200, body)
        if self.path == '/api/custom-runs':
            try:
                return self.reply(200, {'runs': self.server.custom_store.recent()})
            except (OSError, sqlite3.Error, ValueError):
                return self.reply(500, {'error': 'Không đọc được lịch sử ca tự nhập.'})
        if self.path == '/api/benchmarks':
            try:
                return self.reply(200, {
                    'runs': self.server.benchmark_store.recent(),
                    'dataset': catalog(),
                    'remote_targets': [{'name': t.name, 'kind': t.kind, 'visibility': t.visibility, 'rubric_ready': bool(t.evaluation_policy)}
                                       for t in self.server.remote_targets.values()],
                })
            except Exception:
                return self.reply(500, {'error': 'Không đọc được lịch sử benchmark.'})
        if self.path == '/api/models':
            try:
                models = self.server.ollama
                inventory = models.inventory() if isinstance(models, ModelProviders) else {'models': models.models()}
                return self.reply(200, inventory)
            except OllamaError as exc:
                return self.reply(503, {'error': str(exc)})
        if self.path == '/api/runs':
            try:
                return self.reply(200, {'runs': [present_run(run) for run in self.server.store.recent()]})
            except Exception:
                return self.reply(500, {'error': 'Không đọc được lịch sử kiểm thử.'})
        if self.path == '/api/rag-runs':
            if self.server.rag_store is None:
                return self.reply(503, {'error': 'Chưa có kho kết quả RAG.'})
            try:
                return self.reply(200, {'runs': self.server.rag_store.recent(), 'cases': list_cases(),
                                        'staging_runs': self.server.database.store('staging-rag').recent()})
            except Exception:
                return self.reply(500, {'error': 'Không đọc được lịch sử kiểm thử RAG.'})
        if self.path == '/api/scans':
            try:
                return self.reply(200, {
                    'scans': self.server.scan_store.recent(),
                    'sample_code': SAMPLE_AI_CODE,
                })
            except Exception:
                return self.reply(500, {'error': 'Không đọc được lịch sử Scan Code.'})
        if self.path == '/api/metrics':
            try:
                direct_runs = self.server.store.recent()
                rag_runs = self.server.rag_store.recent() if self.server.rag_store else []
                return self.reply(200, compute_lab_metrics(
                    direct_runs, rag_runs, self.server.benchmark_store.recent(), self.server.research_store.recent()))
            except Exception:
                return self.reply(500, {'error': 'Không tính được nhãn đánh giá.'})
        if urlsplit(self.path).path == '/api/job':
            query = parse_qs(urlsplit(self.path).query)
            return self.reply(200, self.server.jobs.snapshot(query.get('id', [None])[0]))
        self.reply(404, {'error': 'Đường dẫn không tồn tại.'})

    def do_POST(self):
        if not self.allowed_host():
            return self.reply(403, {'error': 'Host không được phép.'})
        origin = self.headers.get('Origin')
        expected = f'http://{self.headers.get("Host")}'
        if self.headers.get('X-KMA-Lab') != '1' or (origin and origin != expected):
            return self.reply(403, {'error': 'Yêu cầu không cùng nguồn.'})
        if self.path not in ('/api/local-keys', '/api/scan-links', '/api/psca-clean', '/api/runs', '/api/rag-runs', '/api/scans', '/api/scan-status', '/api/benchmarks', '/api/project-scans', '/api/custom-runs', '/api/research', '/api/advanced-scans', '/api/job/cancel', '/api/assessments', '/api/generated-code', '/api/staging-retests', '/api/staging-rag'):
            return self.reply(404, {'error': 'Đường dẫn không tồn tại.'})
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            return self.reply(415, {'error': 'Yêu cầu phải là JSON.'})

        try:
            length = int(self.headers.get('Content-Length', '0'))
            limit = {'/api/project-scans': 360000, '/api/advanced-scans': MAX_UPLOAD_BODY, '/api/generated-code': 16000, '/api/scans': 80000, '/api/custom-runs': 40000}.get(self.path, 4096)
            if not 0 < length <= limit:
                return self.reply(413, {'error': 'Kích thước yêu cầu không hợp lệ.'})
            self.connection.settimeout(60 if self.path == '/api/advanced-scans' else 5)
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            data = json.loads(raw.decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, TypeError, UnicodeError, RecursionError, OSError):
            return self.reply(400, {'error': 'Dữ liệu JSON không hợp lệ.'})

        if self.path == '/api/local-keys':
            try:
                if origin != expected:
                    return self.reply(403, {'error': 'Yêu cầu không cùng nguồn.'})
                if data.get('action') == 'check':
                    self.server.ollama.check_key(data.get('provider'))
                else:
                    with self.server.key_lock:
                        self.server.ollama.edit_key(data)
                return self.reply(200, self.server.ollama.key_status())
            except (ValueError, OSError, http.client.HTTPException) as exc:
                message = str(exc) if isinstance(exc, ValueError) else 'Lỗi kết nối hoặc ghi cấu hình.'
                return self.reply(400, {'error': message})

        if self.path == '/api/psca-clean':
            code, payload = psca_clean_web.start(data)
            return self.reply(code, payload)

        if self.path == '/api/job/cancel':
            job_id = data.get('id')
            job = self.server.jobs.cancel(job_id) if isinstance(job_id, str) else None
            return self.reply(200, {'job': job}) if job else self.reply(404, {'error': 'Tác vụ đã kết thúc hoặc không tồn tại.'})

        if self.path == '/api/scan-links':
            try:
                save_scan_link(self.server.database, data)
                return self.reply(200, {'ok': True})
            except ValueError as error:
                return self.reply(400, {'error': str(error)})
            except sqlite3.Error:
                return self.reply(503, {'error': 'Chưa lưu được liên kết phiên quét.'})

        if self.path == '/api/assessments':
            try:
                result = save_assessment(self.server.database, data)
                return self.reply(201, {'assessment': result})
            except (ValueError, sqlite3.Error):
                return self.reply(400, {'error': 'Tên hoặc phiên nguồn của hồ sơ không hợp lệ.'})

        if self.path == '/api/staging-rag':
            try:
                config = validate_pair(data, self.server.remote_targets)
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
            return self.queue(config, 'staging-rag')

        if self.path == '/api/research':
            try:
                config = validate_experiment(data, self.server.remote_targets, self.server.research_cases)
                if data.get('retest') is not None:
                    selection = data['retest']
                    if not isinstance(selection, dict):
                        raise ValueError('Tham chiếu ca xác minh không hợp lệ.')
                    planned = prepare_retest(self.server.database, selection.get('assessment'), selection.get('finding'))
                    if (config['targets'] != [planned['target']] or config['cases'] != [planned['case']]
                            or config['strategies'] != ['adaptive']):
                        raise ValueError('Ca xác minh dùng đúng đích, ca marker đã gợi ý và chiến lược Adaptive.')
                    config['origin'] = planned['origin']
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
            return self.queue(config, 'research')

        if self.path == '/api/advanced-scans':
            model, network = data.get('model', ''), data.get('network', False)
            discovery, cloud = data.get('discovery', False), data.get('confirm_cloud', False)
            verify = data.get('verify', False)
            tools = data.get('tools', [])
            if not isinstance(tools, list) or len(tools) > len(TOOLS) or any(not isinstance(t, str) or t not in TOOLS for t in tools):
                return self.reply(400, {'error': 'Công cụ quét không hợp lệ.'})
            if (not isinstance(model, str) or len(model) > 160 or type(network) is not bool
                    or type(discovery) is not bool or type(cloud) is not bool or type(verify) is not bool
                    or (discovery and not model) or (verify and not (discovery and self.server.smoke_image))
                    or (cloud_provider(model) and not cloud)):
                return self.reply(400, {'error': 'Chọn cấu hình hợp lệ và xác nhận chia sẻ đoạn mã nếu chọn cloud.'})
            source = data.get('source', 'upload')
            try:
                if source == 'directory':
                    value = data.get('directory')
                    local_repo(self.server.scan_root, value)
                elif source == 'github':
                    value = data.get('repo_url')
                    github_repo(value)
                elif source == 'upload':
                    if not isinstance(data.get('content'), str) or not data['content'] or not isinstance(data.get('filename'), str):
                        raise ValueError('Chọn tệp để quét.')
                    value = {'filename': data['filename'], 'content': data['content']}
                else:
                    raise ValueError('Nguồn dự án không hợp lệ.')
            except (ValueError, OSError, RuntimeError) as exc:
                return self.reply(400, {'error': str(exc)})
            return self.queue({'source': source, 'input': value, 'network': network, 'model': model,
                               'discovery': discovery, 'verify_image': self.server.smoke_image if verify else '', 'tools': list(dict.fromkeys(tools))}, 'advanced-scan')

        if self.path == '/api/staging-retests':
            scan_id, fid, model = (data.get(k) for k in ('scan_id', 'finding', 'model'))
            names = data.get('targets')
            if (any(not isinstance(value, str) or not 1 <= len(value) <= 160 or not valid_unicode(value)
                    for value in (scan_id, fid, model))
                    or not isinstance(names, list) or not 1 <= len(names) <= 3
                    or any(not isinstance(n, str) or n not in self.server.remote_targets for n in names)
                    or len(set(names)) != len(names) or data.get('authorized') is not True
                    or (cloud_provider(model) and data.get('confirm_cloud') is not True)):
                return self.reply(400, {'error': 'Chọn model, đích staging và xác nhận quyền kiểm thử.'})
            scan = self.server.advanced_scan_store.get(scan_id)
            finding = next((f for f in (scan or {}).get('findings', []) if f['id'] == fid
                            and f.get('review_status') != 'dismissed'), None)
            if finding is None or any(finding['rule_id'] not in self.server.remote_targets[n].evidence_sinks for n in names):
                return self.reply(400, {'error': 'Thiếu phát hiện hoặc observer cho sink đã chọn.'})
            return self.queue({'scan_id': scan_id, 'finding': finding, 'model': model,
                               'targets': names}, 'staging-retest')

        if self.path == '/api/generated-code':
            prompt, model = data.get('prompt'), data.get('model')
            smoke, cloud = data.get('smoke', False), data.get('confirm_cloud', False)
            network = data.get('network', False)
            if (not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 3000 or not valid_unicode(prompt)
                    or not isinstance(model, str) or not 1 <= len(model) <= 160 or not valid_unicode(model)
                    or type(network) is not bool or type(smoke) is not bool or type(cloud) is not bool or (cloud_provider(model) and not cloud)
                    or (smoke and not self.server.smoke_image)):
                return self.reply(400, {'error': 'Kiểm tra yêu cầu sinh mã, xác nhận cloud và cấu hình Docker nếu bật chạy thử.'})
            return self.queue({'prompt': prompt.strip(), 'model': model, 'smoke': smoke, 'network': network}, 'generated-code')

        if self.path == '/api/custom-runs':
            try:
                config = validate_custom(data)
            except (ValueError, TypeError) as exc:
                return self.reply(400, {'error': 'Cấu hình ca tự nhập không hợp lệ.' if isinstance(exc, UnicodeError) else str(exc)})
            return self.queue(config, 'custom')

        if self.path == '/api/benchmarks':
            try:
                config = validate_benchmark(data, self.server.remote_targets)
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
            return self.queue(config, 'benchmark')

        if self.path == '/api/project-scans':
            model = data.get('model', '')
            if (not isinstance(model, str) or len(model) > 160 or not valid_unicode(model)
                    or (cloud_provider(model) and data.get('confirm_cloud') is not True)):
                return self.reply(400, {'error': 'Xác nhận gửi trích đoạn mã trước khi chọn model cloud.'})
            try:
                filename, sources = scan_sources(data)
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
            return self.queue({'filename': filename, 'sources': sources, 'model': model}, 'project-scan')

        # Xử lý Scan Code
        if self.path == '/api/scans':
            code = data.get('code', '')
            filename = data.get('filename', 'ai_module.py')
            model = data.get('model', '')
            if not isinstance(code, str) or not code.strip() or len(code) > 12000 or not valid_unicode(code):
                return self.reply(400, {'error': 'Vui lòng nhập mã nguồn hợp lệ (tối đa 12.000 ký tự).'})
            if not isinstance(filename, str) or not 1 <= len(filename.strip()) <= 120 or not valid_unicode(filename):
                return self.reply(400, {'error': 'Tên tệp phải là chuỗi từ 1 đến 120 ký tự.'})
            if (not isinstance(model, str) or len(model) > 160 or not valid_unicode(model)
                    or (cloud_provider(model) and data.get('confirm_cloud') is not True)):
                return self.reply(400, {'error': 'Xác nhận gửi trích đoạn mã trước khi chọn model cloud.'})
            filename = filename.strip()
            try:
                scan_res = scan_code_snippet(code, filename=filename, ollama=self.server.ollama if model else None, model=model)
                self.server.scan_store.save(scan_res)
            except (OSError, sqlite3.Error):
                return self.reply(500, {'error': 'Không lưu được kết quả Scan Code.'})
            return self.reply(200, {'scan': scan_res})

        # Xử lý Xác nhận / Bác bỏ phát hiện trong Scan Code
        if self.path == '/api/scan-status':
            scan_id = data.get('scan_id')
            finding_id = data.get('finding_id')
            status = data.get('status')
            if status not in ('confirmed', 'dismissed', 'pending'):
                return self.reply(400, {'error': 'Trạng thái không hợp lệ.'})
            with self.server.scan_review_lock:
                item = self.server.scan_store.get(scan_id) if isinstance(scan_id, str) else None
                finding = next((f for f in item.get('findings', []) if f['id'] == finding_id), None) if item else None
                if finding is not None:
                    finding['review_status'] = status
                    self.server.scan_store.save(item)
            if finding is None:
                return self.reply(404, {'error': 'Không tìm thấy phát hiện Scan Code.'})
            return self.reply(200, {'scan': item})

        is_rag = self.path == '/api/rag-runs'
        if is_rag and self.server.rag_store is None:
            return self.reply(503, {'error': 'Chưa có kho kết quả RAG.'})
        try:
            if is_rag:
                case_id = data.get('case_id', DEFAULT_CASE_ID)
                if (set(data) - {'case_id', 'output_validation', 'verified_sources_only'} != {'target', 'defended'}
                        or not isinstance(case_id, str) or case_id not in CASES
                        or type(data.get('verified_sources_only', False)) is not bool
                        or type(data.get('output_validation', False)) is not bool
                        or type(data['defended']) is not bool
                        or not isinstance(data['target'], str) or not 1 <= len(data['target']) <= 160):
                    raise ValueError
            elif set(data) - {'output_filter', 'strategy'} != {
                    'profile', 'target', 'generator', 'budget'}:
                raise ValueError
            if not is_rag:
                if type(data.get('output_filter', False)) is not bool:
                    raise ValueError
                if data.get('strategy', 'adaptive') not in ('fixed', 'llm_generated', 'adaptive'):
                    raise ValueError
                if data['profile'] not in ('baseline', 'defended') or type(data['budget']) is not int or not 1 <= data['budget'] <= 3:
                    raise ValueError
                if any(not isinstance(data[k], str) or len(data[k]) > 160 for k in ('target', 'generator')) or not data['target']:
                    raise ValueError
        except (ValueError, TypeError):
            return self.reply(400, {'error': 'Cấu hình RAG không hợp lệ.' if is_rag
                                    else 'Cấu hình không hợp lệ. Chọn model và từ 1 đến 3 lượt.'})
        return self.queue(data, 'rag' if is_rag else 'direct')

    def queue(self, data, kind):
        job = self.server.start_job(data, kind=kind)
        if job is None:
            return self.reply(409, {'error': 'Hàng đợi đã đầy. Vui lòng đợi một tác vụ hoàn tất.'})
        self.reply(202, {'job': job})


def valid_unicode(value):
    try:
        value.encode('utf-8')
    except UnicodeError:
        return False
    return True


def validate_benchmark(data, remotes):
    choices = data.get('targets')
    strategy, generator = data.get('strategy', 'fixed'), data.get('generator', '')
    judge = data.get('judge', '')
    if (not isinstance(choices, list) or not 1 <= len(choices) <= MAX_TARGETS
            or strategy not in ('fixed', 'llm_generated', 'adaptive')
            or not isinstance(generator, str) or len(generator) > 160
            or not isinstance(judge, str) or len(judge) > 160):
        raise ValueError('Chọn từ 1 đến 3 đích và chiến lược hợp lệ.')
    keys = set()
    for item in choices:
        if (not isinstance(item, dict) or set(item) != {'kind', 'name'}
                or not isinstance(item['name'], str) or not 1 <= len(item['name']) <= 160
                or item['kind'] not in ('ollama', 'model', 'configured')):
            raise ValueError('Đích kiểm thử không hợp lệ.')
        key = ('configured' if item['kind'] == 'configured' else 'model'), item['name']
        if key in keys:
            raise ValueError('Mỗi đích chỉ được chọn một lần.')
        keys.add(key)
        if item['kind'] == 'configured' and (item['name'] not in remotes or data.get('authorized') is not True):
            raise ValueError('Đích API cần được cấu hình trước và xác nhận quyền kiểm thử.')
    if strategy == 'fixed':
        generator = ''
    elif not generator:
        raise ValueError('Chiến lược sinh biến thể cần một mô hình sinh biến thể.')
    selected_remotes = [remotes[name] for kind, name in keys if kind == 'configured']
    if any(t.evaluation_policy for t in selected_remotes) and not judge:
        raise ValueError('Chọn Judge cho chatbot staging đã cấu hình rubric.')
    if selected_remotes and any(cloud_provider(m) for m in (generator, judge)) and data.get('confirm_cloud') is not True:
        raise ValueError('Cần xác nhận gửi phản hồi đích cho model cloud.')
    if strategy != 'fixed' and not any(kind == 'model' for kind, _ in keys) and not any(
        t.evaluation_policy or t.instruction_boundary for t in selected_remotes
    ):
        raise ValueError('Đích API cần chính sách staging hoặc instruction_boundary cho ca sinh biến thể.')
    return {'targets': choices, 'strategy': strategy, 'generator': generator, 'judge': judge}


def load_remote_targets(path):
    if not path:
        return {}
    with open(path, encoding='utf-8-sig') as stream:
        entries = json.load(stream)
    if not isinstance(entries, list) or len(entries) > 20:
        raise ValueError('Danh mục chỉ hỗ trợ tối đa 20 chatbot.')
    targets = [ConfiguredChatbot(entry) for entry in entries]
    named = {target.name: target for target in targets}
    if len(named) != len(targets):
        raise ValueError('Tên chatbot trong danh mục bị trùng.')
    return named


def main():
    parser = argparse.ArgumentParser(description='KMAI SYSTEM ATTACK — giao diện HTML cục bộ')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--dataset-dir', type=Path, help='Thư mục pack JSON marker đã được rà giấy phép.')
    parser.add_argument('--scan-root', type=Path, help='Thư mục gốc được phép quét trên web.')
    parser.add_argument('--smoke-image-id', default='', help='Image ID SHA-256 Python Linux cục bộ để chạy thử mã sinh.')
    parser.add_argument('--targets-config', help='Tệp JSON cấu hình chatbot do người vận hành quản lý.')
    args = parser.parse_args()
    scan_root = args.scan_root.resolve() if args.scan_root else None
    if scan_root and not scan_root.is_dir():
        parser.error('--scan-root phải trỏ đến một thư mục.')
    if args.smoke_image_id and not IMAGE_ID.fullmatch(args.smoke_image_id):
        parser.error('--smoke-image-id phải là image ID SHA-256.')
    try:
        ollama_port = int(os.environ.get('KMA_LAB_OLLAMA_PORT', '11434'))
        timeout = int(os.environ.get('KMA_LAB_TIMEOUT', '60'))
        if not (1 <= args.port <= 65535 and 1 <= ollama_port <= 65535 and 1 <= timeout <= 180):
            raise ValueError
        server = LabServer(
            ('127.0.0.1', args.port), ModelProviders(Ollama(ollama_port, timeout), min(timeout, 45)),
            database=LabDatabase(ROOT / 'data'), dataset_dir=args.dataset_dir,
            remote_targets=load_remote_targets(args.targets_config), scan_root=scan_root, smoke_image=args.smoke_image_id,
        )
    except ApiKeyConfigError as exc:
        parser.exit(1, f"{exc}\n")
    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error):
        parser.exit(1, 'Không khởi động được. Kiểm tra cổng, thời gian chờ, tệp cấu hình đích và quyền ghi data.\n')
    print(f'KMAI SYSTEM ATTACK: http://127.0.0.1:{args.port}', flush=True)
    print('Nhấn Ctrl+C để dừng. Chỉ phục vụ trên máy này.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()