"""Bounded Python interprocedural taint analysis over the indexed call graph."""
import ast
import hashlib

from .agent_sinks import file_arguments, tool_selector, url_argument
from .code_scanner import dotted, is_llm_call, is_retrieval_call
from job_control import checkpoint
from .url_guards import guarded_argument
from .project_graph import body_nodes, load_functions, qualified, resolve_call

MAX_SUMMARY_PASSES = 20
EXEC = {"exec", "eval", "builtins.exec", "builtins.eval", "os.system", "os.popen"}
SUBPROCESS = {"subprocess.run", "subprocess.call", "subprocess.Popen", "subprocess.check_output",
              "subprocess.check_call"}

def sink_name(func, node, instance_types):
    name = qualified(func, node)
    root, _, attr = name.partition(".")
    if attr == "run" and instance_types.get(root, "").rsplit(".", 1)[-1] == "PythonREPL":
        return "execute"
    if name in EXEC:
        return "execute"
    if name in SUBPROCESS and any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
                                  for k in node.keywords):
        return "shell"
    if name in {"pickle.load", "pickle.loads", "dill.load", "dill.loads", "joblib.load",
                "cloudpickle.load", "cloudpickle.loads", "marshal.loads", "pandas.read_pickle"}:
        return "deserialize"
    if name == "torch.load" and not any(k.arg == "weights_only" and isinstance(k.value, ast.Constant)
                                         and k.value.value is True for k in node.keywords):
        return "deserialize"
    if name in {"markupsafe.Markup", "django.utils.safestring.mark_safe"}:
        return "html"
    if url_argument(node, name, instance_types) is not None:
        return ("guarded_url" if guarded_argument(func.url_guards or {}, node,
                                                   url_argument(node, name, instance_types)) else "url")
    if tool_selector(node) is not None:
        return "tool"
    if any(arg is not None for arg in file_arguments(node, name)):
        return "path"
    if name.rsplit(".", 1)[-1] in ("upsert", "add_documents", "add_texts") and any(
        hint in name.casefold() for hint in ("vector", "chroma", "collection", "store", "index")
    ):
        return "vector_write"
    if name.rsplit(".", 1)[-1] in ("execute", "executemany", "run_cypher", "execute_query", "exec_driver_sql"):
        return "query"
    return ""


def source_kind(func, expr):
    api = qualified(func, expr)
    if expr in (func.model_calls or {}) or is_llm_call(expr) or api in {"openai.ChatCompletion.create", "openai.Completion.create"}:
        return "LLM"
    if is_retrieval_call(expr):
        return "RAG"
    if api in {"input", "builtins.input"} or api.startswith(("flask.request.", "request.args.", "request.form.",
                                                             "request.query_params.", "request.get_json")):
        return "INPUT"
    if api in {"requests.get", "requests.post", "httpx.get", "httpx.post", "urllib.request.urlopen"}:
        return "NETWORK"
    return None


SINK_RULES = {
    "execute": ("KMA-INTERFILE-TAINT", "LLM05", "high", "Thực thi mã từ dữ liệu qua lời gọi hàm"),
    "shell": ("KMA-INTERFILE-TAINT", "LLM05", "high", "Thực thi shell từ dữ liệu qua lời gọi hàm"),
    "query": ("KMA-PY-QUERY-TAINT", "LLM05", "high", "Chuỗi truy vấn động đến SQL/Cypher"),
    "deserialize": ("KMA-PY-DESERIALIZE-TAINT", "LLM03", "high", "Dữ liệu đi tới trình nạp/deserialization cần rà soát"),
    "vector_write": ("KMA-PY-VECTOR-WRITE-TAINT", "LLM08", "medium", "Dữ liệu chưa xác minh đi tới thao tác ghi vector"),
    "html": ("KMA-PY-HTML-TAINT", "LLM05", "high", "Dữ liệu đi tới hàm đánh dấu HTML an toàn"),
    "url": ("KMA-AI-URL-TAINT", "LLM06", "high", "URL do LLM điều khiển đi vào HTTP client"),
    "guarded_url": ("KMA-AI-URL-TAINT", "LLM06", "medium", "URL do LLM điều khiển có allowlist, cần rà redirect và DNS"),
    "tool": ("KMA-AI-TOOL-DISPATCH", "LLM06", "high", "LLM chọn trực tiếp công cụ trong registry"),
    "path": ("KMA-PY-PATH-TAINT", None, "medium", "Đường dẫn từ dữ liệu không tin cậy cần kiểm tra phạm vi"),
}


def analyze_function(func, functions, summaries):
    values = {arg.arg: {i} for i, arg in enumerate(func.args)}
    edges, returns, sinks = [], set(), {}
    nodes = list(body_nodes(func.node.body))
    direct_statements = set(func.node.body)
    instance_types = {target.id: qualified(func, node.value)
                      for node in nodes if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                      for target in node.targets if isinstance(target, ast.Name)}

    def bind_sink(key, origins):
        if origins:
            sinks.setdefault(key, set()).update(origins)

    def taint(expr):
        if isinstance(expr, ast.Name):
            return values.get(expr.id, set())
        if isinstance(expr, ast.Call):
            dest = resolve_call(func, expr, functions)
            if dest:
                results, downstream = summaries[dest]
                params = functions[dest].args
                positions = {a.arg: i for i, a in enumerate(params)}
                bound = (functions[dest].owner and isinstance(expr.func, ast.Attribute)
                         and isinstance(expr.func.value, ast.Name) and func.args
                         and expr.func.value.id == func.args[0].arg
                         and not any(dotted(d) == "staticmethod" for d in functions[dest].node.decorator_list))
                mapped = {i + int(bool(bound)): taint(a) for i, a in enumerate(expr.args)}
                mapped.update({positions[k.arg]: taint(k.value) for k in expr.keywords if k.arg in positions})

                def rebind(origins):
                    out = set()
                    for origin in origins:
                        out.update(mapped.get(origin, set()) if isinstance(origin, int) else {origin})
                    return out

                for key, origins in downstream.items():
                    bind_sink(key, rebind(origins))
                return rebind(results)
            sink = sink_name(func, expr, instance_types)
            if sink:
                arg = (expr.args[0] if expr.args else next(
                    (kw.value for kw in expr.keywords if kw.arg in
                     ("f", "file", "filename", "path", "data", "obj", "query", "statement", "documents", "vectors", "args")),
                    None))
                api = qualified(func, expr)
                inputs = (file_arguments(expr, api) if sink == "path" else
                          (url_argument(expr, api, instance_types),) if sink in ("url", "guarded_url") else
                          (tool_selector(expr),) if sink == "tool" else (arg,))
                for value in inputs:
                    bind_sink((sink, func.key, func.file, expr.lineno, expr.col_offset), taint(value))
            source = source_kind(func, expr)
            if source:
                return {(source, func.key, func.file, expr.lineno)}
            if isinstance(expr.func, ast.Attribute) and expr.func.attr in ("strip", "lstrip", "rstrip", "split", "replace", "read", "decode", "json"):
                return taint(expr.func.value)
            # Unknown calls do not invent a source or propagate it across an opaque API.
            return set()
        if isinstance(expr, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return set()
        result = set()
        for child in ast.iter_child_nodes(expr):
            result.update(taint(child))
        return result

    for node in nodes:
        if isinstance(node, ast.Call):
            dest = resolve_call(func, node, functions)
            if dest:
                edges.append({"source": func.key, "target": dest, "file": func.file, "line": node.lineno,
                              "target_file": functions[dest].file, "role": "resolved_call"})
            taint(node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            assigned = taint(node.value) if node.value is not None else set()
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(target, ast.Name):
                    if node in direct_statements and not isinstance(node, ast.AugAssign):
                        values[target.id] = set(assigned)
                    else:
                        values.setdefault(target.id, set()).update(assigned)
        elif isinstance(node, ast.Return) and node.value is not None:
            returns.update(taint(node.value))
    return (returns, sinks), edges


def analyze_python_project(sources):
    functions, functions_seen = load_functions(sources)
    limits = ["function_cap"] if len(functions) < functions_seen else []
    summaries = {name: (set(), {}) for name in functions}
    edges = []
    for _ in range(MAX_SUMMARY_PASSES):
        checkpoint()
        updated, edges = {}, []
        for name, func in functions.items():
            updated[name], calls = analyze_function(func, functions, summaries)
            edges.extend(calls)
        if updated == summaries:
            break
        summaries = updated
    else:
        limits.append("summary_pass_cap")

    findings = {}
    for root, (_, downstream) in summaries.items():
        for (sink, callee, file, line, column), origins in downstream.items():
            for source in origins:
                if not isinstance(source, tuple) or (sink in ("url", "guarded_url", "tool") and source[0] != "LLM") or (source[1] == callee and sink in ("execute", "shell")):
                    continue
                kind, origin, src_file, src_line = source
                fingerprint = f"{sink}:{file}:{line}:{column}:{src_file}:{src_line}"
                fid = hashlib.sha256(fingerprint.encode()).hexdigest()[:16]
                rule, category, severity, title = SINK_RULES[sink]
                confidence = "medium"
                if kind == "LLM" and sink in ("execute", "shell"):
                    severity, confidence = "critical", "high"
                if kind not in ("LLM", "RAG") and category == "LLM05":
                    category = None
                findings[fid] = {
                    "id": fid, "rule_id": rule, "severity": severity, "category": category,
                    "confidence": confidence, "location": {"file": file, "line": line},
                    **({"sink_column": column} if sink in ("execute", "shell") else {}),
                    "title": title,
                    "description": f"Nguồn {kind} trong {origin} đi tới {sink} trong {callee}. Ngữ cảnh: {root}.",
                    "source": {"kind": kind, "symbol": origin, "file": src_file, "line": src_line},
                    "sink": {"kind": sink, "symbol": callee}, "review_status": "pending",
                }
    if len(edges) > 1000:
        limits.append("edge_output_cap")
    if len(findings) > 250:
        limits.append("finding_output_cap")
    return {"edges": edges[:1000], "findings": list(findings.values())[:250],
            "functions": functions, "limited": bool(limits), "limit_reasons": limits,
            "functions_seen": functions_seen, "functions_analyzed": len(functions)}


