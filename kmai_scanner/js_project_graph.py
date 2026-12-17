"""Optional Tree-sitter JS/TS parser for static ESM imports and call edges."""
import posixpath
import re
from pathlib import PurePosixPath

from .js_taint import js_findings

JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"}
IMPORT = re.compile(r"^import\s+(.*?)\s+from\s+['\"]([^'\"]+)['\"]", re.S)


def js_graph(sources, *, include_functions=False):
    files = {file: text for file, text in sources.items() if PurePosixPath(file).suffix.lower() in JS_SUFFIXES}
    if not files:
        return {"status": "no_js_ts", "edges": [], "imports": [], "parsed_files": 0}
    try:
        from tree_sitter import Language, Parser
        import tree_sitter_javascript as js
        import tree_sitter_typescript as ts
    except ImportError:
        return {"status": "tree_sitter_unavailable", "edges": [], "imports": [], "parsed_files": 0}

    parsers = {".ts": Parser(Language(ts.language_typescript())), ".tsx": Parser(Language(ts.language_tsx())),
               "js": Parser(Language(js.language()))}
    edges, external, errors, indexed = [], set(), [], {}
    for file, text in files.items():
        buf = text.encode()
        parsed = parsers.get(PurePosixPath(file).suffix.lower(), parsers["js"]).parse(buf).root_node
        if parsed.has_error:
            errors.append(file)

        def raw(node, buf=buf):
            return buf[node.start_byte:node.end_byte].decode()

        aliases, libraries = {}, {}
        for node in parsed.children:
            if node.type != "import_statement":
                continue
            module_node = node.child_by_field_name("source")
            if module_node is None:
                continue
            module = raw(module_node)[1:-1]
            if not module.startswith("."):
                parts = module.split("/")
                name = "/".join(parts[:2]) if module.startswith("@") else parts[0]
                match = IMPORT.match(raw(node))
                if match:
                    clause = match[1].strip()
                    names = re.search(r"\{(.*)\}", clause, re.S)
                    if names:
                        for item in names[1].split(","):
                            parts = item.strip().split()
                            if len(parts) in (1, 3):
                                libraries[parts[-1]] = module+"."+parts[0]
                    default = clause.split(",")[0].strip()
                    namespace = re.search(r"\*\s+as\s+(\w+)", clause)
                    if default.isidentifier() or namespace:
                        libraries[namespace[1] if namespace else default] = module
                if not module.startswith("node:") and module not in {"fs", "path", "http", "https", "child_process", "url", "crypto"}:
                    external.add(("npm", name))
                continue
            path = posixpath.normpath(posixpath.join(posixpath.dirname(file), module))
            candidates = [path, *(path+x for x in sorted(JS_SUFFIXES)),
                          *(path+"/index"+x for x in sorted(JS_SUFFIXES))]
            dest = next((c for c in candidates if c in files), None)
            match = IMPORT.match(raw(node))
            if not dest or not match:
                continue
            clause = match[1].strip().removeprefix("type ")
            named = re.search(r"\{(.*)\}", clause, re.S)
            if named:
                for item in named[1].split(","):
                    parts = item.strip().removeprefix("type ").split()
                    if len(parts) in (1, 3):
                        aliases[parts[-1]] = (dest, parts[0])
            default = clause.split(",")[0].strip()
            if default.isidentifier():
                aliases[default] = (dest, "default")
            namespace = re.search(r"\*\s+as\s+(\w+)", clause)
            if namespace:
                aliases[namespace[1]] = (dest, "*")

        for top in parsed.named_children:
            declaration = top.child_by_field_name("declaration") if top.type == "export_statement" else top
            if declaration and declaration.type in ("function_declaration", "generator_function_declaration"):
                name = declaration.child_by_field_name("name")
                if name:
                    indexed[(file, raw(name))] = (declaration, raw, aliases, libraries)
                    if top.type == "export_statement" and raw(top).lstrip().startswith("export default "):
                        indexed[(file, "default")] = (declaration, raw, aliases, libraries)
        stack = [(parsed, "<module>")]
        while stack:
            node, owner = stack.pop()
            if node.type in ("function_declaration", "method_definition", "generator_function_declaration"):
                name = node.child_by_field_name("name")
                owner = raw(name) if name else owner
            if node.type == "call_expression":
                call = node.child_by_field_name("function")
                if call:
                    name = raw(call)
                    root, _, prop = name.partition(".")
                    if root in aliases:
                        dest, symbol = aliases[root]
                        if symbol != "*" or prop.isidentifier():
                            edges.append({"source": f"{file}:{owner}", "target": f"{dest}:{prop if symbol == '*' else symbol}",
                                          "file": file, "target_file": dest, "line": node.start_point.row + 1,
                                          "role": "esm_import_call"})
            stack.extend((child, owner) for child in reversed(node.named_children))
    findings, taint_limited = js_findings(indexed)
    result = {"findings": findings, "taint_scope": "static_esm_named_functions",
            "status": "partial_parse" if errors else "completed", "edges": edges[:1000],
            "imports": sorted(external), "parsed_files": len(files), "parse_errors": errors, "limited": taint_limited or len(edges) > 1000}
    if include_functions:
        result["functions"] = {}
        for (file, name), (node, _, _, _) in list(indexed.items())[:120]:
            symbol = f"{file}:{name}"
            result["functions"][symbol] = {"symbol":symbol,"file":file,
                "line":node.start_point.row+1,"end_line":node.end_point.row+1,
                "calls":[{"name":edge["target"],"line":edge["line"]} for edge in edges
                         if edge["source"]==symbol][:24]}
    return result
