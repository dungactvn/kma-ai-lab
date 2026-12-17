"""Check the default opt-in boundary of LangChain-style request tools."""
import ast


def requests_tools_without_optin(tree, dotted):
    wrappers = {alias.asname or alias.name for node in tree.body if isinstance(node, ast.ImportFrom)
                and node.module == "langchain_community.utilities.requests"
                for alias in node.names if alias.name == "GenericRequestsWrapper"}
    if not wrappers:
        return
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    open_bases = set()
    for node in classes:
        if not any(isinstance(part, ast.AnnAssign) and dotted(part.target) == "requests_wrapper"
                   and dotted(part.annotation) in wrappers for part in node.body):
            continue
        constructors = [part for part in node.body if isinstance(part, ast.FunctionDef) and part.name == "__init__"]
        if not any(requires_optin(init, dotted) for init in constructors):
            open_bases.add(node.name)
    for node in classes:
        if not any(dotted(base) in open_bases for base in node.bases):
            continue
        for part in node.body:
            if not isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef)) or part.name not in ("_run", "_arun"):
                continue
            for call in ast.walk(part):
                if isinstance(call, ast.Call) and dotted(call.func).startswith("self.requests_wrapper."):
                    yield call.lineno


def requires_optin(init, dotted):
    if not init.args.kwarg:
        return False
    for stmt in init.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            continue
        if not isinstance(stmt, ast.If) or not isinstance(stmt.test, ast.UnaryOp) or not isinstance(stmt.test.op, ast.Not):
            return False
        call = stmt.test.operand
        if (not isinstance(call, ast.Call) or dotted(call.func) != init.args.kwarg.arg + ".get"
                or call.keywords or len(call.args) not in (1, 2)
                or not isinstance(call.args[0], ast.Constant) or call.args[0].value != "allow_dangerous_requests"
                or (len(call.args) == 2 and not (isinstance(call.args[1], ast.Constant) and call.args[1].value is False))):
            return False
        return bool(stmt.body and isinstance(stmt.body[0], ast.Raise) and not stmt.orelse)
    return False
