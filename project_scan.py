"""Bounded, read-only Python project scanning."""
import base64
import io
import stat
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import PurePosixPath

from advanced_scan import agent_review
from kmai_scanner.code_scanner import llm_second_opinion, scan_code_snippet
from kmai_scanner.project_graph import python_project_graph
from kmai_scanner.query_syntax import parser_status
from kmai_scanner.scanner_findings import annotate_source_context, remove_agent_sink_duplicates, remove_unknown_execution_duplicates

MAX_ZIP = 262144
MAX_FILES = 12
MAX_SOURCE_BYTES = 48000
MAX_SOURCE_CHARS = 12000
MAX_REPORT_FINDINGS = 250
MAX_REPORT_EDGES = 500
IGNORED = {".git", ".venv", "venv", "node_modules", "__pycache__"}


def scan_sources(data):
    filename, encoded = data.get("filename"), data.get("content")
    if not isinstance(filename, str) or not 1 <= len(filename) <= 120 or not isinstance(encoded, str):
        raise ValueError("Thiếu tên tệp hoặc dữ liệu tệp.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ValueError("Dữ liệu tệp Base64 không hợp lệ.") from exc
    try:
        filename.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Tên tệp không hợp lệ.") from exc
    if not 0 < len(raw) <= MAX_ZIP or any(c in filename for c in ("/", "\\", "\x00")):
        raise ValueError("Tên tệp hoặc kích thước tệp không hợp lệ (tối đa 256 KiB).")
    if filename.lower().endswith(".py"):
        files = [(filename, raw)]
    elif filename.lower().endswith(".zip"):
        files = python_files(raw)
    else:
        raise ValueError("Chọn tệp Python .py hoặc dự án .zip.")
    if not files:
        raise ValueError("Không tìm thấy tệp Python .py trong ZIP.")
    sources = []
    for path, content in files:
        try:
            code = content.decode("utf-8-sig")
        except UnicodeError as exc:
            raise ValueError(f"{path} cần mã hóa UTF-8.") from exc
        if len(content) > MAX_SOURCE_BYTES or len(code) > MAX_SOURCE_CHARS:
            raise ValueError(f"{path} vượt 12.000 ký tự.")
        sources.append((path, code))
    return filename, sources


def python_files(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 250:
                raise ValueError("ZIP chứa quá 250 mục.")
            files = {}
            for entry in entries:
                if entry.is_dir():
                    continue
                path = PurePosixPath(entry.filename)
                if path.suffix.lower() != ".py" or IGNORED.intersection(path.parts):
                    continue
                if (path.is_absolute() or ".." in path.parts or len(entry.filename) > 240
                        or any(c in entry.orig_filename for c in ("\\", "\x00", ":"))
                        or stat.S_ISLNK(entry.external_attr >> 16)
                        or str(path).casefold() in files):
                    raise ValueError("ZIP chứa đường dẫn Python không hợp lệ hoặc trùng.")
                if len(files) >= MAX_FILES or entry.file_size > MAX_SOURCE_BYTES:
                    raise ValueError("ZIP tối đa 12 tệp Python, mỗi tệp tối đa 12.000 ký tự.")
                with archive.open(entry) as source:
                    files[str(path).casefold()] = (str(path), source.read(MAX_SOURCE_BYTES + 1))
            return list(files.values())
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError) as exc:
        raise ValueError("ZIP lỗi, mã hóa hoặc dùng phương thức nén không được hỗ trợ.") from exc


def execute_project_scan(store, ollama, filename, sources, model, on_progress):
    if model and model not in ollama.models():
        raise ValueError("Model phân tích đã chọn không khả dụng.")
    findings, graph, files = [], [], []
    for index, (path, code) in enumerate(sources, 1):
        result = scan_code_snippet(code, path, resolve_calls=False)
        findings.extend(result["findings"])
        graph.extend({**edge, "file": path} for edge in result["graph"])
        files.append({"file": path, "status": result.get("status", "scanned")})
        on_progress(index, len(sources) + int(bool(model)))
    try:
        resolved = python_project_graph(sources)
    except RecursionError:
        resolved = {"findings": [], "edges": [], "limited": True}
    findings.extend(resolved["findings"])
    graph.extend(resolved["edges"])
    # Prioritize slices around inter-file taint, then use bounded single-file snippets when there is no such path.
    severity = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    findings = remove_agent_sink_duplicates(remove_unknown_execution_duplicates(findings))
    annotate_source_context(findings)
    findings.sort(key=lambda item: severity[item["severity"]])
    omitted = {"findings": max(0, len(findings) - MAX_REPORT_FINDINGS),
               "graph_edges": max(0, len(graph) - MAX_REPORT_EDGES)}
    findings = findings[:MAX_REPORT_FINDINGS]
    graph = graph[:MAX_REPORT_EDGES]
    review, graph_review = "", {}
    if model:
        candidates = [item for item in findings if item["rule_id"] != "KMA-SYNTAX-001"]
        if resolved and resolved["findings"]:
            graph_review = agent_review(ollama, model, resolved)
            if graph_review:
                review = f"Agent đã rà {len(graph_review)} lát đồ thị quanh phát hiện liên tệp."
            elif candidates:
                review = llm_second_opinion(ollama, model, candidates)
        elif candidates:
            review = llm_second_opinion(ollama, model, candidates)
        else:
            review = "Chưa có phát hiện tĩnh để gửi AI đánh giá lại."
        on_progress(len(sources) + 1, len(sources) + 1)
    report = {"id": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat(),
              "filename": filename, "scanner_version": "kma_project_scan_v2", "query_syntax": parser_status(), "files": files,
              "findings": findings, "graph": graph, "omitted": omitted, "llm_review": review,
              "graph_review": graph_review, "llm_model": model, "graph_limited": resolved["limited"]}
    store.save(report)
    return report
