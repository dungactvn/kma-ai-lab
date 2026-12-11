"""Conservative recognition of exact-URL membership guards in straight-line Python."""
import ast
from urllib.parse import urlsplit


def literal_urls(node):
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)) or not 1 <= len(node.elts) <= 32:
        return ()
    values = []
    for item in node.elts:
        if not isinstance(item, ast.Constant) or not isinstance(item.value, str) or len(item.value) > 512:
            return ()
        try:
            url = urlsplit(item.value)
        except ValueError:
            return ()
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            return ()
        values.append(item.value)
    return tuple(values)


def collect_url_guards(tree):
    result = {}

    def calls(expr, guards, lists):
        if any(isinstance(n, (ast.Lambda, ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp, ast.NamedExpr))
               for n in ast.walk(expr)):
            guards.clear()
        for node in ast.walk(expr):
            if isinstance(node, ast.Call):
                if guards:
                    result[node] = {name: values for name, (_, values) in guards.items()}
                # A mutable allowlist passed to, or used as receiver of, an unknown call may change.
                touched = {x.id for x in ast.walk(node) if isinstance(x, ast.Name)} & lists.keys()
                for name in touched:
                    lists.pop(name)
                for key, (allowlist, _) in list(guards.items()):
                    if allowlist in touched:
                        del guards[key]

    def walk(statements, lists, guards):
        for statement in statements:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = statement.args
                params = {a.arg for a in (*args.args, *args.posonlyargs, *args.kwonlyargs)}
                local = {n.id for n in ast.walk(statement) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
                walk(statement.body, {k: v for k, v in lists.items() if k not in params | local}, {})
                continue
            if isinstance(statement, ast.ClassDef):
                walk(statement.body, lists.copy(), {})
                continue
            if isinstance(statement, ast.If):
                calls(statement.test, guards, lists)
                node = statement.test
                membership = None
                if (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.left, ast.Name)
                        and isinstance(node.ops[0], (ast.In, ast.NotIn))):
                    right, = node.comparators
                    label = right.id if isinstance(right, ast.Name) else None
                    values = lists.get(label) if label is not None else literal_urls(right)
                    if values:
                        membership = node.left.id, (label, values)
                body, alternate = guards.copy(), guards.copy()
                if membership:
                    name, pair = membership
                    (body if isinstance(node.ops[0], ast.In) else alternate)[name] = pair
                b_lists, a_lists = lists.copy(), lists.copy()
                b_lists, body = walk(statement.body, b_lists, body)
                a_lists, alternate = walk(statement.orelse, a_lists, alternate)
                # A single terminal guard dominates its fall-through. Other branches must agree.
                if statement.body and isinstance(statement.body[-1], (ast.Return, ast.Raise)):
                    lists, guards = a_lists, alternate
                elif statement.orelse and isinstance(statement.orelse[-1], (ast.Return, ast.Raise)):
                    lists, guards = b_lists, body
                else:
                    lists = {k: v for k, v in b_lists.items() if a_lists.get(k) == v}
                    guards = {k: v for k, v in body.items() if alternate.get(k) == v}
                continue
            if isinstance(statement, (ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar,
                                      ast.With, ast.AsyncWith, ast.Match)):
                lists, guards = {}, {}
                continue
            calls(statement, guards, lists)
            stores = {n.id for n in ast.walk(statement) if isinstance(n, ast.Name)
                      and isinstance(n.ctx, (ast.Store, ast.Del))}
            stores.update(n.value.id for n in ast.walk(statement) if isinstance(n, ast.Subscript)
                          and isinstance(n.ctx, (ast.Store, ast.Del)) and isinstance(n.value, ast.Name))
            for key in stores:
                lists.pop(key, None)
            for key, (label, _) in list(guards.items()):
                if key in stores or label in stores:
                    del guards[key]
            if isinstance(statement, (ast.Assign, ast.AnnAssign)) and (values := literal_urls(statement.value)):
                for target in statement.targets if isinstance(statement, ast.Assign) else (statement.target,):
                    if isinstance(target, ast.Name):
                        lists[target.id] = values

        return lists, guards

    walk(tree.body, {}, {})
    return result


def guarded_argument(guards, call, argument):
    return isinstance(argument, ast.Name) and argument.id in guards.get(call, {})
