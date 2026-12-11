"""Heuristic Python HTTP checks. Findings require review in application context."""
import ast
import re

CLIENTS = {"requests", "httpx", "aiohttp", "urllib.request"}
METHODS = {"get", "post", "put", "patch", "delete", "head", "request", "urlopen", "urlretrieve", "stream"}
URL_PARAMS = {"url", "target_url", "destination_url", "callback_url", "webhook_url", "endpoint"}
AUTH_NAMES = {"login_required", "jwt_required", "auth_required", "requires_auth", "authenticate",
              "require_auth", "verify_token", "get_current_user", "Depends", "Security"}
WRITE = {"post", "put", "patch", "delete"}
SECRET = re.compile(r"api_?key|secret|passw(or)?d|access_?token|private_?key|^token$", re.I)
SYSTEM_FIELDS = {"system", "system_prompt", "system_instruction", "system_message"}
FILE_CALLS = {"open", "io.open", "builtins.open", "flask.send_file", "send_file",
              "os.open", "os.remove", "os.unlink", "os.listdir", "pathlib.Path"}
DANGEROUS_FLAGS = {
    "allow_dangerous_deserialization": ("KMA-AI-UNSAFE-DESERIALIZATION", "Cho phép giải tuần tự nguy hiểm"),
    "allow_dangerous_code": ("KMA-AI-UNSAFE-CODE", "Cho phép thực thi mã do agent tạo"),
}


class HTTPChecks(ast.NodeVisitor):
    def __init__(self, dotted):
        self.dotted = dotted
        self.aliases = {}
        self.inputs = set()
        self.secrets = set()
        self.client_types = {}
        self.results = []

    def name(self, node):
        name = self.dotted(node)
        root, separator, rest = name.partition(".")
        return self.aliases.get(root, root) + separator + rest

    def visit_Import(self, node):
        for alias in node.names:
            if alias.asname:
                self.aliases[alias.asname] = alias.name

    def visit_ImportFrom(self, node):
        if not node.level and node.module:
            for alias in node.names:
                self.aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    def _function(self, node):
        decorators = [d for d in node.decorator_list if isinstance(d, ast.Call)]
        routes = [(d, self.name(d.func).rpartition(".")) for d in decorators]
        routes = [(d, method) for d, (obj, _, method) in routes
                  if obj.rsplit(".", 1)[-1] in {"app", "router", "bp", "blueprint", "api"}
                  and method in WRITE | {"get", "route", "api_route"}]
        writes = any(method in WRITE or any(
            kw.arg == "methods" and any(isinstance(v, ast.Constant) and isinstance(v.value, str)
                                        and v.value.lower() in WRITE for v in ast.walk(kw.value))
            for kw in dec.keywords
        ) for dec, method in routes)
        guarded = any(
            self.name(x).rsplit(".", 1)[-1] in AUTH_NAMES
            for top in [*node.decorator_list, node.args, *node.body]
            for x in ast.walk(top) if isinstance(x, (ast.Name, ast.Attribute))
        )
        if writes and not guarded:
            self.results.append((node.lineno, "KMA-HTTP-ROUTE-AUTH", "Route ghi dữ liệu chưa thấy xác thực cục bộ",
                                 "Kiểm tra dependency, middleware hoặc gateway xác thực trước khi kết luận.", "medium"))
        old, old_clients, old_secrets = self.inputs, self.client_types, self.secrets
        self.secrets = set(old_secrets)
        self.client_types = dict(old_clients)
        args = node.args
        self.inputs = {a.arg for a in (*args.args, *args.posonlyargs, *args.kwonlyargs)
                       if routes and a.arg.lower() in URL_PARAMS}
        for stmt in node.body:
            self.visit(stmt)
        self.inputs, self.client_types, self.secrets = old, old_clients, old_secrets

    visit_FunctionDef = visit_AsyncFunctionDef = _function

    def user_input(self, node):
        for item in ast.walk(node):
            if isinstance(item, ast.Name) and item.id in self.inputs:
                return True
            if isinstance(item, ast.Attribute) and self.name(item).split(".")[-2:] in (
                ["request", "args"], ["request", "form"], ["request", "query_params"], ["request", "get_json"],
                ["request", "json"], ["request", "files"], ["request", "values"]
            ):
                return True
        return False

    def visit_Assign(self, node):
        if isinstance(node.value, ast.Call):
            module, _, constructor = self.name(node.value.func).rpartition(".")
            if module in CLIENTS and constructor in {"Client", "AsyncClient", "Session", "ClientSession"}:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.client_types[target.id] = module
        self.bind(node.targets, node.value, node.lineno)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.bind([node.target], node.value, node.lineno)
        self.generic_visit(node)

    def secret_input(self, node):
        return any(
            isinstance(x, ast.Name) and (x.id in self.secrets or SECRET.search(x.id))
            or isinstance(x, ast.Attribute) and SECRET.search(x.attr)
            or isinstance(x, ast.Subscript) and self.name(x.value) == "os.environ"
                and isinstance(x.slice, ast.Constant) and isinstance(x.slice.value, str) and SECRET.search(x.slice.value)
            or isinstance(x, ast.Call) and self.name(x.func) in {"os.getenv", "os.environ.get"}
                and x.args and isinstance(x.args[0], ast.Constant) and isinstance(x.args[0].value, str)
                and SECRET.search(x.args[0].value)
            for x in ast.walk(node)
        )

    def system_secret(self, line, value):
        if self.secret_input(value):
            self.results.append((line, "KMA-AI-SYSTEM-SECRET", "Đưa dữ liệu bí mật vào system prompt",
                                 "Giữ thông tin xác thực bên ngoài nội dung truyền cho mô hình.", "high"))

    def bind(self, targets, value, line):
        untrusted, secret = self.user_input(value), self.secret_input(value)
        for target in targets:
            name = self.dotted(target).rsplit(".", 1)[-1]
            if name.lower() in SYSTEM_FIELDS:
                self.system_secret(line, value)
            if isinstance(target, ast.Name):
                self.inputs.discard(name)
                self.secrets.discard(name)
                if untrusted:
                    self.inputs.add(name)
                if secret:
                    self.secrets.add(name)

    def visit_Dict(self, node):
        pairs = {k.value: v for k, v in zip(node.keys, node.values)
                 if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        role = pairs.get("role")
        if isinstance(role, ast.Constant) and role.value == "system" and "content" in pairs:
            self.system_secret(node.lineno, pairs["content"])
        self.generic_visit(node)

    def visit_Call(self, node):
        chain = self.name(node.func)
        module, _, method = chain.rpartition(".")
        for kw in node.keywords:
            if kw.arg in DANGEROUS_FLAGS and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                rule, title = DANGEROUS_FLAGS[kw.arg]
                self.results.append((node.lineno, rule, title,
                                     "Rà nguồn đầu vào, tắt cờ nếu không cần và dùng định dạng hoặc công cụ bị giới hạn.", "high"))
            if kw.arg in SYSTEM_FIELDS or (kw.arg == "content" and method == "SystemMessage"):
                self.system_secret(node.lineno, kw.value)
        if method == "SystemMessage" and node.args:
            self.system_secret(node.lineno, node.args[0])
        if method == "render_template_string":
            template = node.args[0] if node.args else next(
                (k.value for k in node.keywords if k.arg in {"source", "template_string"}), None)
            if template is not None and self.user_input(template):
                self.results.append((node.lineno, "KMA-HTTP-SSTI", "Input đi vào mã nguồn template Flask",
                                     "Dùng template cố định và truyền input qua biến dữ liệu của template.", "high"))
        if chain in FILE_CALLS:
            filename = node.args[0] if node.args else next(
                (k.value for k in node.keywords if k.arg in {"file", "path", "path_or_file"}), None)
            if filename is not None and self.user_input(filename):
                self.results.append((node.lineno, "KMA-HTTP-PATH-TAINT", "Đường dẫn tệp nhận dữ liệu từ request",
                                     "Rà danh sách tệp cho phép hoặc kiểm tra đường dẫn chuẩn hóa nằm trong thư mục gốc.", "high"))

        module = self.client_types.get(module, module)
        if chain in ("app.run", "application.run", "uvicorn.run") and any(
            k.arg == "debug" and isinstance(k.value,ast.Constant) and k.value.value is True for k in node.keywords
        ):
            self.results.append((node.lineno,"KMA-HTTP-DEBUG","Khởi động server với debug=True",
                                 "Rà cấu hình triển khai và tắt debug ngoài môi trường phát triển.","medium"))
        cors = method in ("CORS", "CORSMiddleware") or (method == "add_middleware" and node.args
               and self.name(node.args[0]).rsplit(".",1)[-1] == "CORSMiddleware")
        if cors and any(k.arg in ("origins","allow_origins") and any(
            isinstance(value,ast.Constant) and value.value == "*" for value in ast.walk(k.value)
        ) for k in node.keywords):
            self.results.append((node.lineno,"KMA-HTTP-CORS-WILDCARD","CORS cho phép origin *",
                                 "Đối chiếu dữ liệu trả về và danh sách origin cần truy cập.","medium"))
        if module in CLIENTS and method in METHODS | {"Client", "AsyncClient", "Session"}:
            if any(k.arg in ("verify", "ssl") and isinstance(k.value, ast.Constant) and k.value.value is False
                   for k in node.keywords):
                self.results.append((node.lineno, "KMA-HTTP-TLS-VERIFY", "Tắt xác minh TLS",
                                     "Bật xác minh chứng chỉ hoặc cấu hình CA tin cậy.", "high"))
            index = 1 if method in ("request", "stream") else 0
            url = next((k.value for k in node.keywords if k.arg in ("url", "fullurl")), None)
            if url is None and len(node.args) > index:
                url = node.args[index]
            redirects = any(k.arg in ("follow_redirects", "allow_redirects") and isinstance(k.value, ast.Constant)
                            and k.value.value is True for k in node.keywords)
            url_helper = redirects and isinstance(url, ast.Name) and url.id.lower() in URL_PARAMS
            if url is not None and method in METHODS and (self.user_input(url) or url_helper):
                self.results.append((node.lineno, "KMA-HTTP-SSRF", "URL có thể đi thẳng vào HTTP client",
                                     "Rà kiểm tra scheme, tên miền, địa chỉ đích và chuyển hướng trước khi gọi.", "medium"))
        self.generic_visit(node)
