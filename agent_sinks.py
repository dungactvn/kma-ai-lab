"""Sinks used by Python's local and interprocedural LLM taint analysis."""
import ast

CLIENTS = {"requests", "httpx", "urllib.request", "aiohttp"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "request", "stream", "urlopen", "urlretrieve"}
CLIENT_CONSTRUCTORS = {
    "requests.Session", "httpx.Client", "httpx.AsyncClient", "aiohttp.ClientSession"
}
FILE_APIS = {"open", "builtins.open", "io.open", "os.open", "pathlib.Path.open",
             "os.remove", "os.unlink", "shutil.rmtree", "shutil.copy", "shutil.move"}


def argument(call, index, *names):
    return next((kw.value for kw in call.keywords if kw.arg in names),
                call.args[index] if len(call.args) > index else None)


def url_argument(call, name, instances=None):
    base, _, method = name.rpartition(".")
    if instances:
        base = instances.get(base, base)
    if base in CLIENT_CONSTRUCTORS:
        base = base.rpartition(".")[0]
    if base in CLIENTS and method in HTTP_METHODS:
        return argument(call, 1 if method in {"request", "stream"} else 0, "url", "fullurl")
    return None


def file_arguments(call, name):
    if name in FILE_APIS:
        yield argument(call, 0, "file", "path", "src")
        if name in {"shutil.copy", "shutil.move"}:
            yield argument(call, 1, "dst")
    if (isinstance(call.func, ast.Attribute) and call.func.attr in {"write_text", "write_bytes", "open", "unlink"}
            and isinstance(call.func.value, ast.Call)):
        path = call.func.value
        if isinstance(path.func, ast.Name) and path.func.id == "Path" or (
            isinstance(path.func, ast.Attribute) and path.func.attr == "Path"
        ):
            yield argument(path, 0)


def tool_selector(call):
    func = call.func
    if isinstance(func, ast.Subscript):
        registry = func.value.id if isinstance(func.value, ast.Name) else getattr(func.value, "attr", "")
        if any(part in registry.casefold() for part in ("tool", "action", "command", "handler", "dispatch")):
            return func.slice
    return None
