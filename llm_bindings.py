"""Track call sites whose receiver originates at a known model constructor."""
import ast

LANGCHAIN = {
    "langchain", "langchain_core", "langchain_community", "langchain_openai", "langchain_ollama",
    "langchain_anthropic", "langchain_google_genai", "langchain_groq", "langchain_huggingface",
    "langchain_mistralai", "langchain_aws", "langchain_cohere",
}
LANGCHAIN_MODELS = {
    "OpenAI", "AzureOpenAI", "OpenAIChat", "ChatOpenAI", "AzureChatOpenAI",
    "Ollama", "OllamaLLM", "ChatOllama", "ChatAnthropic", "Anthropic",
    "ChatGoogleGenerativeAI", "GoogleGenerativeAI", "ChatGroq", "HuggingFacePipeline",
    "HuggingFaceEndpoint", "ChatHuggingFace", "LlamaCpp", "ChatLlamaCpp", "GPT4All",
    "ChatMistralAI", "ChatBedrock", "ChatCohere", "Cohere",
}
CALLABLE_MODELS = {"llama_cpp.Llama"}
SDK_CLIENTS = {"openai.OpenAI", "openai.AsyncOpenAI", "openai.AzureOpenAI", "openai.AsyncAzureOpenAI",
               "anthropic.Anthropic", "anthropic.AsyncAnthropic", "groq.Groq", "groq.AsyncGroq"}
MODEL_METHODS = {"invoke", "ainvoke", "predict", "apredict", "generate", "agenerate", "batch",
                 "stream", "chat", "create_completion", "create_chat_completion"}
SDK_METHODS = {"chat.completions.create", "completions.create", "messages.create", "responses.create"}


def is_callable_model(path):
    root, _, tail = path.partition(".")
    return path in CALLABLE_MODELS or (root in LANGCHAIN and tail.rsplit(".", 1)[-1] in LANGCHAIN_MODELS)


def reference(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = reference(node.value)
        return f"{parent}.{node.attr}" if parent else ""
    return ""


def local_names(body):
    names, external = set(), set()
    pending = list(body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            continue
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            external.update(node.names)
        if isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        pending.extend(ast.iter_child_nodes(node))
    return names - external


class _Bindings(ast.NodeVisitor):
    def __init__(self):
        self.imports = {}
        self.models = {}
        self.calls = {}

    def import_path(self, node):
        root, sep, rest = reference(node).partition(".")
        return self.imports[root] + sep + rest if root in self.imports else ""

    def clear(self, name):
        self.imports.pop(name, None)
        for key in tuple(self.models):
            if key == name or key.startswith(name + "."):
                del self.models[key]

    def assign(self, target, value):
        if isinstance(target, (ast.Tuple, ast.List)):
            if isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
                for child, expression in zip(target.elts, value.elts):
                    self.assign(child, expression)
            else:
                for child in target.elts:
                    self.assign(child, None)
            return
        name = reference(target)
        if not name:
            return
        imported = self.import_path(value)
        model = self.models.get(reference(value))
        if isinstance(value, ast.Call):
            constructor = self.import_path(value.func)
            if is_callable_model(constructor) or constructor in SDK_CLIENTS:
                model = constructor
        self.clear(name)
        if model:
            self.models[name] = model
        if imported and isinstance(target, ast.Name):
            self.imports[name] = imported

    def visit_Import(self, node):
        for alias in node.names:
            name = alias.asname or alias.name.split(".")[0]
            self.clear(name)
            self.imports[name] = alias.name if alias.asname else name

    def visit_ImportFrom(self, node):
        for alias in node.names:
            name = alias.asname or alias.name
            self.clear(name)
            if node.module and not node.level and alias.name != "*":
                self.imports[name] = f"{node.module}.{alias.name}"

    def visit_Assign(self, node):
        self.visit(node.value)
        for target in node.targets:
            self.assign(target, node.value)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit(node.value)
            self.assign(node.target, node.value)

    visit_NamedExpr = visit_AnnAssign

    def visit_AugAssign(self, node):
        self.visit(node.value)
        self.assign(node.target, None)

    def visit_Delete(self, node):
        for target in node.targets:
            self.assign(target, None)

    def visit_Call(self, node):
        name = reference(node.func)
        receiver = self.models.get(name, "")
        if isinstance(node.func, ast.Call):
            receiver = self.import_path(node.func.func)
        if is_callable_model(receiver):
            self.calls[node] = receiver
        elif isinstance(node.func, ast.Attribute):
            head, _, tail = name.partition(".")
            root = self.models.get(head, "")
            receiver = self.models.get(reference(node.func.value), "")
            if (root in SDK_CLIENTS and tail in SDK_METHODS) or (
                is_callable_model(receiver) and node.func.attr in MODEL_METHODS
            ):
                self.calls[node] = root if root in SDK_CLIENTS else receiver
        self.generic_visit(node)

    def visit_For(self, node):
        self.visit(node.iter)
        original = self.imports.copy(), self.models.copy()
        self.assign(node.target, None)
        for stmt in node.body:
            self.visit(stmt)
        self.intersect(*original)
        for stmt in node.orelse:
            self.visit(stmt)
        self.intersect(*original)

    visit_AsyncFor = visit_For

    def intersect(self, imports, models):
        self.imports = {key: value for key, value in self.imports.items() if imports.get(key) == value}
        self.models = {key: value for key, value in self.models.items() if models.get(key) == value}

    def visit_If(self, node):
        self.visit(node.test)
        original_imports, original_models = self.imports.copy(), self.models.copy()
        for stmt in node.body:
            self.visit(stmt)
        body_imports, body_models = self.imports, self.models
        self.imports, self.models = original_imports, original_models
        for stmt in node.orelse:
            self.visit(stmt)
        self.intersect(body_imports, body_models)

    def visit_FunctionDef(self, node):
        for expr in (*node.decorator_list, *node.args.defaults, *(x for x in node.args.kw_defaults if x is not None)):
            self.visit(expr)
        self.clear(node.name)
        imports, models = self.imports, self.models
        self.imports, self.models = imports.copy(), models.copy()
        args = node.args
        for name in local_names(node.body):
            self.clear(name)
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
            if arg:
                self.clear(arg.arg)
        for stmt in node.body:
            self.visit(stmt)
        self.imports, self.models = imports, models

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.clear(node.name)
        imports, models = self.imports, self.models
        self.imports, self.models = imports.copy(), models.copy()
        for stmt in node.body:
            self.visit(stmt)
        self.imports, self.models = imports, models

    def visit_Lambda(self, node):
        # Do not inherit model bindings through anonymous callable parameters.
        pass


def constructor_calls(tree):
    bindings = _Bindings()
    bindings.visit(tree)
    return bindings.calls
