"""Classify dynamic query templates without executing a statement or opening a database."""
import ast
import re
from functools import lru_cache
from string import Formatter

try:
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError
except ImportError:
    sqlglot = None

try:
    from antlr4 import BailErrorStrategy, CommonTokenStream, InputStream
    from antlr4.error.ErrorListener import ErrorListener
    from antlr4.error.Errors import ParseCancellationException
    from antlr4_cypher import CypherLexer, CypherParser
except ImportError:
    CypherParser = None


SLOT = "kmai_slot"
CYPHER_START = re.compile(r"^\s*(?:(?:optional\s+)?match|merge|create)\s*\(", re.I)
GRAPH_CALL = re.compile(r"^\s*call\s+(?:apoc|db|dbms|gds)\.", re.I)
SQL_CALL = re.compile(r"^\s*call\s+(?=[\w.`\"]+\s*\()", re.I)
SQL_START = re.compile(
    r"^\s*(?:select\b|with\b|insert\s+into\b|update\b|delete\s+from\b|"
    r"(?:drop|create|alter|truncate)\s+table\b)", re.I)
# Limited shapes for installs without the optional grammar dependencies.
SQL_BASIC = re.compile(
    r"^\s*(?:select\s+[\w.*()]+(?:\s*,\s*[\w.*()]+){0,11}\s+from\s+[\w.`\"]+|"
    r"insert\s+into\s+[\w.`\"]+|update\s+[\w.`\"]+\s+set\b|delete\s+from\s+[\w.`\"]+|"
    r"(?:drop|create|alter|truncate)\s+table\s+[\w.`\"]+)", re.I)
CYPHER_BASIC = re.compile(r"\)\s*(?:where|return|set|delete|remove|with)\s+[^\n;]+", re.I)
PERCENT_FIELD = re.compile(r"%(?:\([^)]+\))?[#0 +\-]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsa%]")


def parser_status():
    return {"sql": "sqlglot" if sqlglot is not None else "limited",
            "cypher": "antlr4-cypher" if CypherParser is not None else "limited"}


def template_text(node):
    """Preserve the positions of interpolations when building a parseable skeleton."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else SLOT for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return template_text(node.left) + template_text(node.right)
    if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)
            and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str)):
        return PERCENT_FIELD.sub(lambda match: "%" if match[0] == "%%" else SLOT, node.left.value)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format"
            and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str)):
        return "".join(text + (SLOT if field is not None else "")
                       for text, field, _, _ in Formatter().parse(node.func.value.value))
    return SLOT


def cypher_valid(text):
    class StrictLexerErrors(ErrorListener):
        def syntaxError(self, recognizer, offendingSymbol, line, column, msg, exc):
            raise ParseCancellationException(msg)

    lexer = CypherLexer(InputStream(text))
    lexer.removeErrorListeners()
    lexer.addErrorListener(StrictLexerErrors())
    tokens = CommonTokenStream(lexer)
    tokens.fill()
    if len(tokens.tokens) > 512:
        return False
    parser = CypherParser(tokens)
    parser.removeErrorListeners()
    parser._errHandler = BailErrorStrategy()
    parser.buildParseTrees = False
    parser.script()
    return tokens.LA(1) == -1 and parser.getNumberOfSyntaxErrors() == 0


@lru_cache(maxsize=256)
def query_kind(text):
    if len(text) > 4096 or SLOT not in text:
        return None
    if CYPHER_START.match(text) or GRAPH_CALL.match(text):
        if CypherParser is None:
            return "cypher" if CYPHER_BASIC.search(text) else None
        try:
            return "cypher" if cypher_valid(text) else None
        except (ParseCancellationException, RecursionError):
            return None
    call = SQL_CALL.match(text)
    if not call and not SQL_START.match(text):
        return None
    if sqlglot is None:
        return "sql" if SQL_BASIC.match(text) else None
    try:
        statements = sqlglot.parse("SELECT " + text[call.end():] if call else text)
    except (SqlglotError, RecursionError):
        return None
    if call:
        if len(statements) != 1 or not isinstance(statements[0], exp.Select):
            return None
        projection = statements[0].expressions
        return "sql" if len(projection) == 1 and isinstance(projection[0], (exp.Func, exp.Dot)) else None
    roots = (exp.Select, exp.SetOperation, exp.Insert, exp.Update, exp.Delete, exp.Drop,
             exp.Create, exp.Alter, exp.TruncateTable)
    return "sql" if statements and all(isinstance(statement, roots) for statement in statements) else None
