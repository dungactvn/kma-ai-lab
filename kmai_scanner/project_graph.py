"""Bounded, conservative Python call graph and cross-function taint summaries."""
import ast
import importlib.util
from dataclasses import dataclass
from pathlib import PurePosixPath

from .code_scanner import dotted
from .llm_bindings import constructor_calls
from .url_guards import collect_url_guards

MAX_FUNCTIONS = 400


@dataclass
class Function:
    key: str
    file: str
    module: str
    node: ast.AST
    aliases: dict
    owner: str = ""
    model_calls: dict | None = None
    url_guards: dict | None = None

    @property
    def args(self):
        args = self.node.args
        return [*args.posonlyargs, *args.args, *args.kwonlyargs]


def body_nodes(body):
    """Walk a function body without attributing nested functions to the parent."""
    for node in body:
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            yield from body_nodes(ast.iter_child_nodes(node))


def resolve_aliases(body, package):
    aliases = {}
    for node in body_nodes(body):
        if isinstance(node, ast.Import):
            for part in node.names:
                aliases[part.asname or part.name.split(".")[0]] = part.name if part.asname else part.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level:
                try:
                    mod = importlib.util.resolve_name("." * node.level + mod, package)
                except ImportError:
                    continue
            for part in node.names:
                if part.name != "*":
                    aliases[part.asname or part.name] = f"{mod}.{part.name}" if mod else part.name
    return aliases


def load_functions(sources):
    indexed = {}
    for path, content in sources:
        file = PurePosixPath(path)
        module = ".".join(file.with_suffix("").parts)
        package = module.rpartition(".")[0]
        if file.stem == "__init__":
            module = package
        try:
            parsed = ast.parse(content, filename=path)
            aliases = resolve_aliases(parsed.body, package)
            model_calls = constructor_calls(parsed)
            url_guards = collect_url_guards(parsed)
        except (SyntaxError, ValueError, RecursionError):
            continue
        members = [(node, "") for node in parsed.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        members += [(method, node.name) for node in parsed.body if isinstance(node, ast.ClassDef)
                    for method in node.body if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node, owner in members:
            key = ".".join(x for x in (module, owner, node.name) if x)
            indexed[key] = Function(key, path, module, node,
                                    {**aliases, **resolve_aliases(node.body, package)}, owner, model_calls, url_guards)
    return dict(list(indexed.items())[:MAX_FUNCTIONS]), len(indexed)


def qualified(func, call):
    name = dotted(call.func)
    root, sep, rest = name.partition(".")
    if root in func.aliases:
        return func.aliases[root] + sep + rest
    return name


def resolve_call(func, call, functions):
    name = qualified(func, call)
    if func.owner and func.args and name.startswith(func.args[0].arg+"."):
        name = f"{func.module}.{func.owner}."+name.partition(".")[2]
    local_name = f"{func.module}.{name}"
    return name if name in functions else local_name if local_name in functions else None


def python_project_graph(sources):
    """Compatibility entry point for callers that need graph edges and taint findings."""
    from .py_taint import analyze_python_project
    return analyze_python_project(sources)


def function_outline(func):
    """Expose names, locations and calls only. String literals never enter the tool output."""
    calls = [{"name": qualified(func, node), "line": node.lineno}
             for node in body_nodes(func.node.body) if isinstance(node, ast.Call)]
    return {"symbol": func.key, "file": func.file, "line": func.node.lineno,
            "parameters": [a.arg for a in func.args], "calls": calls[:24]}
