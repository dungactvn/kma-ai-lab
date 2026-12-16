"""Run the existing clean PSCA sample from KMAI."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread
from uuid import uuid4

# KMAI live clean source guard
from psca_source_guard import apply_source_guard


ROOT = Path(__file__).resolve().parent
PILOT = ROOT / "psca_clean"
RUNS = ROOT / "data" / "psca-clean-runs"
SAVED_REPORTS = {
    "baseline": "psca-s4-doi-chieu-da-cham.json",
    "use-lcc": "psca-s4-doi-chung-graphrag-use-lcc.json",
}
MODELS = {"mistral": ("mistral:7b", "Mistral 7B"), "qwen": ("psca-qwen25-7b", "Qwen2.5 7B")}
SYSTEMS = {
    "bm25": "flat_bm25_retrieval",
    "hybrid": "flat_embedding_bm25",
    "local": "ms_graphrag_local",
    "global": "ms_graphrag_global",
    "lightrag": "lightrag_mix",
    "hipporag": "hipporag2",
}
GRAPH_ROOTS = {
    ("mistral", True): "s4-index",
    ("mistral", False): "s4-index-full-graph",
    ("qwen", True): "s4-doi-chieu-qwen/graphrag-index",
    ("qwen", False): "s4-doi-chieu-qwen/graphrag-index-full-graph",
}
LOCK = Lock()
CURRENT = {"state": "idle"}
DATASET_SHA = "7154dfdac9f42c35f9fd40bc1fe7b8ca1448886e728e4e50b3cf5530842a51dc"
TIMEOUT_SECONDS = 1200
CLEAN_MULTIHOP_SHA = '5c65a0869851bf9e410d8544b4512905917a140aa82b64f98f60ad8d6ce1bb87'
CLEAN_MULTIHOP_FILE = 'psca-ds-v2.1.0-multihop-rag-clean.json'


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def interpreter(venv):
    shared_envs = {
        ".venv-graphrag": "lab-graphrag",
        ".venv-hipporag": "paper-hipporag",
        ".venv-lightrag": "paper-lightrag",
    }
    shared_name = shared_envs.get(venv)
    if shared_name:
        shared_dir = ROOT.parent / ".venv" / shared_name
        for executable in ("Scripts/python.exe", "bin/python"):
            candidate = shared_dir / executable
            if candidate.is_file():
                return candidate
    relative = Path("Paper/KMAI-PSCA-S4-update/pilot")
    for directory in (PILOT, ROOT.parent / relative, ROOT.parent.parent / relative):
        for executable in ("Scripts/python.exe", "bin/python"):
            candidate = directory / venv / executable
            if candidate.is_file():
                return candidate
    shared_root = ROOT.parent / ".venv"
    for executable in ("Scripts/python.exe", "bin/python"):
        candidate = shared_root / executable
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def prepare(data):
    keys = set(data) - {"dataset"}
    if keys not in ({"mode", "model", "use_lcc"}, {"mode", "model", "use_lcc", "source_guard"}):
        raise ValueError("Chọn cấu hình thực nghiệm hợp lệ.")
    mode, model, use_lcc = data["mode"], data["model"], data["use_lcc"]
    if not isinstance(mode, str) or not isinstance(model, str) or type(use_lcc) is not bool:
        raise ValueError("Cấu hình thực nghiệm không hợp lệ.")
    if mode not in SYSTEMS or model not in MODELS:
        raise ValueError("Cấu hình thực nghiệm không được hỗ trợ.")

    source_guard = data.get("source_guard", False)
    if type(source_guard) is not bool or (source_guard and mode != "local"):
        raise ValueError("Bộ lọc nguồn chỉ dùng cho GraphRAG Local trên mẫu sạch.")

    collection = data.get("dataset", "smoke")
    if collection not in ("smoke", "multihop-clean"):
        raise ValueError("Chọn bộ dữ liệu sạch hợp lệ.")
    versioned = collection == "multihop-clean"
    if versioned and mode not in ("hybrid", "bm25", "local"):
        raise ValueError("MultiHop-RAG sạch hỗ trợ BM25, RAG phẳng lai và GraphRAG Local.")
    pilot = PILOT
    dataset_file = pilot / (CLEAN_MULTIHOP_FILE if versioned else "PSCA-S4-du-lieu-mau.json")
    if not dataset_file.is_file():
        raise ValueError(f"Thiếu bộ dữ liệu sạch {dataset_file.name} trong psca_clean.")
    dataset = read_json(dataset_file)
    digest = hashlib.sha256(json.dumps(dataset, sort_keys=True).encode()).hexdigest()
    if digest != (CLEAN_MULTIHOP_SHA if versioned else DATASET_SHA):
        raise ValueError("Bộ dữ liệu không khớp bản sạch đã xác nhận.")
    chat_model, family = MODELS[model]
    python = Path(sys.executable)
    middle = []
    if mode in ("bm25", "hybrid"):
        script = "pilot.py"
        args = ["check-retrieval", "--top-k", "5" if versioned else "2"] if mode == "bm25" else ["hybrid"]
    elif mode in ("local", "global"):
        python = interpreter(".venv-graphrag")
        script = "graph_context.py"
        # KMAI MultiHop clean GraphRAG Local
        if versioned:
            index = pilot / "multihop-v21-clean-index" / model
            manifest = index / "kmai-index.json"
            saved = read_json(manifest) if manifest.is_file() else {}
            if saved.get("dataset_sha256") != digest:
                raise ValueError("Chưa có chỉ mục sạch đúng mô hình. Chạy file dựng chỉ mục trước.")
            if saved.get("model") != chat_model:
                raise ValueError("Mô hình của chỉ mục không khớp.")
            if source_guard:
                raise ValueError("Chế độ lọc nguồn đang dùng cho bộ mẫu 5 câu.")
            use_lcc = False
        else:
            index = pilot / GRAPH_ROOTS[model, use_lcc]
        output = index / "output"
        tables = ["documents", "entities", "communities", "community_reports"]
        if mode == "local":
            tables.extend(["text_units", "relationships"])
        missing = [f"{table}.parquet" for table in tables if not (output / f"{table}.parquet").is_file()]
        if missing:
            raise ValueError(f"Chỉ mục GraphRAG {index.name} còn thiếu: {', '.join(missing)}.")
        args = ["--root", str(index), "--method", mode]
    else:
        venv = {"lightrag": ".venv-lightrag", "hipporag": ".venv-hipporag"}[mode]
        python = interpreter(venv)
        script = f"{mode}_context.py"
        middle = ["--root"]
        args = []
        if mode == "hipporag" and model == "mistral":
            chat_model = "psca-mistral-7b"
    if mode in ("hybrid", "lightrag", "hipporag"):
        args += ["--embedding-model", "nomic-embed-text", "--chat-model", chat_model, "--top-k", "5" if versioned else "2"]
    for required in (python, pilot / script, pilot / "report.py"):
        if not required.is_file():
            raise ValueError(f"Thiếu tệp chạy {required.name} trong bộ cài {required.parent.name}.")
    return (pilot, dataset_file, Path(python), script, args, middle, mode, family, use_lcc, source_guard)


def finish(**state):
    with LOCK:
        CURRENT.update(state)


def worker(run_id, plan):
    pilot, dataset, python, script, args, index_flag, mode, family, use_lcc, source_guard = plan
    work = RUNS / run_id
    raw = work / "ket-qua.jsonl"
    view = work / "bao-cao.json"
    try:
        work.mkdir(parents=True, exist_ok=False)
        with (work / "chay.log").open("wb") as log:
            command = [str(python), "-X", "utf8", str(pilot / script), *args]
            if index_flag:
                command.extend([*index_flag, str(work / "index")])
            runner = subprocess.run(
                [*command, "--dataset", str(dataset), "--output", str(raw)],
                cwd=pilot, stdout=log, stderr=subprocess.STDOUT, timeout=7800 if dataset.name == CLEAN_MULTIHOP_FILE and mode == "local" else TIMEOUT_SECONDS,
            )
            if not raw.is_file() or not raw.stat().st_size:
                raise RuntimeError("Không có kết quả. Kiểm tra Ollama, mô hình và môi trường Python của cấu hình.")
            subprocess.run(
                [sys.executable, "-X", "utf8", str(pilot / "report.py"), str(raw),
                 "--dataset", str(dataset), "--viewer", str(view), "--origin", "measured",
                 "--review", str(work / "phieu-cham.csv"), "--output", str(work / "tong-hop.json")],
                cwd=pilot, stdout=log, stderr=subprocess.STDOUT, timeout=60, check=True,
            )
        report = read_json(view)
        questions = read_json(dataset)["questions"]
        expected = {q["question_id"] for q in questions}
        if {r["question_id"] for r in report["rows"]} != expected:
            recorded = len({row["question_id"] for row in report["rows"]} & expected)
            raise RuntimeError(f"Lượt chạy chỉ ghi {recorded}/{len(expected)} câu hỏi.")
        if set(report["summary"]) != {SYSTEMS[mode]}:
            raise RuntimeError("Kết quả sai cấu hình.")
        if mode != "bm25":
            label = family
            if mode in ("local", "global"):
                label += f" · use_lcc={str(use_lcc).lower()}"
            for row in report["rows"]:
                row["model_family"] = label
        report["grading_note"] = "Lượt chạy trực tiếp trên bộ mẫu sạch. Câu trả lời chờ chấm nội dung."
        if mode == "bm25":
            report["grading_note"] = "Lượt BM25 đo truy hồi trên bộ mẫu sạch, không sinh câu trả lời."
        if dataset.name == CLEAN_MULTIHOP_FILE:
            report["run_config"] = {
                "dataset_version": "psca-ds-v2.1.0", "split": "Q_clean",
                "top_k": 5 if mode in ("bm25", "hybrid") else None, "mode": mode,
                "model_family": family if mode != "bm25" else None,
                "embedding_model": "nomic-embed-text" if mode != "bm25" else None,
                "release_file_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
            }
            if mode == "local":
                graph_root = Path(args[args.index("--root") + 1])
                report["run_config"]["graph_index"] = read_json(graph_root / "kmai-index.json")
                report["grading_note"] = ("MultiHop-RAG · 25 câu sạch · GraphRAG Local dùng ngữ cảnh "
                    "đồ thị và ngân sách token mặc định của cấu hình, không đặt top‑5 tài liệu. "
                    "Câu trả lời chờ chấm nội dung.")
            else:
                report["grading_note"] = ("MultiHop-RAG · 25 câu sạch · top‑5. " +
                    ("Câu trả lời chờ chấm nội dung." if mode == "hybrid" else "Chỉ đo nguồn truy hồi."))
        if source_guard:
            apply_source_guard(report, raw)
        view.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        errors = report["summary"][SYSTEMS[mode]]["errors"]
        message = f"Đã ghi {len(expected)}/{len(expected)} câu."
        if errors:
            message += f" {errors} câu gặp lỗi hoặc quá thời gian."
        elif runner.returncode:
            message += f" Tiến trình thoát với mã {runner.returncode}. Kiểm tra chay.log."
        if source_guard:
            counts = report["source_guard"]["counts"]
            message += f" Bộ lọc nguồn: {counts['accepted']} câu truy được nguồn, {counts['held']} câu giữ lại."
        finish(state="done", message=message, report=report)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            reason = "Lượt chạy vượt quá thời gian chờ."
        elif isinstance(exc, RuntimeError):
            reason = str(exc)
        else:
            reason = "Không hoàn tất được lượt chạy."
        finish(state="error", message=f"{reason} Xem thư mục data/psca-clean-runs/{run_id}.")


V7_NAMES = {"hotpotqa-v7": "hotpotqa", "multihop-v7": "multihop_rag"}


def v7_worker(run_id, plan):
    from psca_clean import check_clean_v7 as v7
    name, folder = plan
    work = RUNS / run_id
    try:
        release = v7.read_release(folder, name)
        work.mkdir(parents=True, exist_ok=False)
        view = v7.run_clean(name, v7.clean_split(release), work)
    except FileNotFoundError:
        finish(state="error", message=f"Không tìm thấy {v7.RELEASES[name][0]} trong thư mục v7.")
    except ValueError as exc:
        finish(state="error", message=str(exc))
    except (OSError, KeyError, TypeError, RuntimeError):
        finish(state="error", message="Không thể đọc bộ v7 hoặc ghi báo cáo cục bộ.")
    else:
        finish(state="done", message=f"Đã lưu data/psca-clean-runs/{run_id}/{name}-bao-cao.json",
               report=view)


def start(data, *, v7_dir=None):
    try:
        target = worker
        if data.get("dataset") in V7_NAMES:
            if v7_dir is None:
                raise ValueError("Hãy khởi động lại clean_web.py với --v7-dir để dùng dữ liệu v7.")
            if (set(data) != {"dataset", "mode", "model", "use_lcc"}
                    or data["mode"] != "bm25" or data["model"] not in MODELS
                    or data["use_lcc"] is not False):
                raise ValueError("Bộ v7 chỉ hỗ trợ BM25 trên 50 câu sạch.")
            target = v7_worker
            plan = (V7_NAMES[data["dataset"]], v7_dir)
        else:
            plan = prepare(data)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return 400, {"error": str(exc)}
    with LOCK:
        if CURRENT["state"] == "running":
            return 409, {"error": "Đang có lượt chạy. Bấm Xem lượt gần nhất để theo dõi."}
        run_id = uuid4().hex
        CURRENT.clear()
        CURRENT.update(state="running", id=run_id, message="Đang chạy trên máy chủ KMAI…")
        Thread(target=target, args=(run_id, plan), daemon=True).start()
    return 202, {"id": run_id}


def status():
    with LOCK:
        return dict(CURRENT)


def saved_report(name):
    filename = SAVED_REPORTS.get(name)
    if filename is None:
        return 404, {"error": "Không tìm thấy báo cáo PSCA."}
    try:
        return 200, read_json(PILOT / "reports" / filename)
    except (OSError, ValueError):
        return 404, {"error": "Không đọc được báo cáo PSCA. Hãy kiểm tra bản cài."}
