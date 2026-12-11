"""Conservative JS/TS taint summaries for direct ESM calls and named functions."""
import hashlib
import re

from job_control import checkpoint

SOURCE = re.compile(r"(?:\.(?:chat\.completions|responses|messages|ChatCompletion)\.create|\.(?:invoke|generateContent|ainvoke))$")
SINKS = {"eval", "globalThis.eval", "Function", "globalThis.Function",
         "child_process.exec", "child_process.execSync", "node:child_process.exec", "node:child_process.execSync"}
FUNCTIONS = {"function_declaration", "generator_function_declaration", "function_expression", "arrow_function", "method_definition"}


def walk(nodes):
    stack = list(reversed(nodes))
    while stack:
        node = stack.pop()
        yield node
        if node.type not in FUNCTIONS:
            stack.extend(reversed(node.named_children))


def summaries_for(owner, definition, indexed, previous):
    node, raw, aliases, libraries = definition
    params = node.child_by_field_name("parameters")
    params = [raw(x.child_by_field_name("pattern") or x) for x in params.named_children] if params else []
    bound = {name: {i} for i, name in enumerate(params) if name.isidentifier()}
    returns, sinks = set(), {}

    def add_sink(key, origins):
        if origins:
            sinks.setdefault(key, set()).update(origins)

    def flow(expr, depth=0):
        if expr is None or depth >= 40 or expr.type in FUNCTIONS:
            return set()
        if expr.type == "identifier":
            return bound.get(raw(expr), set())
        if expr.type in ("call_expression", "new_expression"):
            call = expr.child_by_field_name("function") or expr.child_by_field_name("constructor")
            args = expr.child_by_field_name("arguments")
            name = raw(call) if call else ""
            root, _, attr = name.partition(".")
            dest, symbol = aliases.get(root, (owner[0], root))
            callee = (dest, attr if symbol == "*" else symbol)
            inputs = [flow(x, depth+1) for x in args.named_children] if args else []
            if callee in indexed and (not attr or symbol == "*"):
                ret, downstream = previous[callee]

                def rebind(origins):
                    merged = set()
                    for origin in origins:
                        merged.update(inputs[origin] if isinstance(origin, int) and origin < len(inputs)
                                      else set() if isinstance(origin, int) else {origin})
                    return merged

                for sink, origins in downstream.items():
                    add_sink(sink, rebind(origins))
                return rebind(ret)
            api = libraries.get(root, root) + ("."+attr if attr else "")
            if SOURCE.search(api) and (re.search(r"llm|client|openai|groq|gemini|anthropic|chain", api, re.I)
                                       or api.endswith(".generateContent")):
                return {(owner, expr.start_point.row+1)}
            if api in SINKS and inputs:
                add_sink((owner, expr.start_point.row+1, api), set().union(*inputs) if api.endswith("Function") else inputs[0])
            return set()
        result = set()
        for child in expr.named_children:
            result.update(flow(child, depth+1))
        return result

    body = node.child_by_field_name("body")
    for expr in walk(body.named_children if body else []):
        if expr.type in ("variable_declarator", "assignment_expression"):
            name = expr.child_by_field_name("name") or expr.child_by_field_name("left")
            value = expr.child_by_field_name("value") or expr.child_by_field_name("right")
            if name and name.type == "identifier":
                bound.setdefault(raw(name), set()).update(flow(value))
        elif expr.type == "return_statement":
            if expr.named_children:
                returns.update(flow(expr.named_children[0]))
        elif expr.type in ("call_expression", "new_expression"):
            flow(expr)
    return returns, sinks


def js_findings(indexed):
    limited = len(indexed) > 120
    indexed = dict(list(indexed.items())[:120])
    old = {key: (set(), {}) for key in indexed}
    for _ in range(12):
        checkpoint()
        fresh = {key: summaries_for(key, fn, indexed, old) for key, fn in indexed.items()}
        if fresh == old:
            break
        old = fresh
    else:
        limited = True
    findings = {}
    for _, sinks in old.values():
        for (sink, line, api), origins in sinks.items():
            for origin in origins:
                if not isinstance(origin, tuple) or origin[0][0] == sink[0]:
                    continue
                source, source_line = origin
                key = (sink, line, source, source_line)
                fid = hashlib.sha256(repr(key).encode()).hexdigest()[:16]
                findings[key] = {"id": fid, "rule_id": "KMA-JS-ESM-TAINT", "category": "LLM05", "severity": "high",
                                 "title": "Đầu ra LLM đi qua import JS/TS tới điểm thực thi", "confidence": "medium",
                                 "location": {"file": sink[0], "line": line}, "review_status": "pending",
                                 "description": f"{source[0]}:{source_line} ({source[1]}) → {sink[1]} → {api}.",
                                 "source": {"file":source[0],"line":source_line,"symbol":":".join(source)},
                                 "sink": {"kind":api,"symbol":":".join(sink)}}
    return list(findings.values())[:250], limited or len(findings) > 250
