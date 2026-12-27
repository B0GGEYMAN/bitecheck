"""The rules that set a status. Code decides, never a model."""
import ast
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from bitecheck.runner import Run

FAILING = ("failed", "error")
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_LIBRARIES = {"pandas", "numpy", "pyarrow"}

# Libraries a test imports only to replace something real ("mock" is matched by substring).
_FAKING_LIBRARIES = {"flexmock", "freezegun", "time_machine", "responses", "httpretty",
                     "moto", "fakeredis", "vcr", "pretend"}
# Names that build a fake object or reach into a real one, wherever they appear.
_FAKING_NAMES = {"MonkeyPatch", "SimpleNamespace", "ModuleType", "make_dataclass", "new_class", "setattr",
                 "delattr", "__setattr__", "__delattr__", "__dict__", "__builtins__"}
_FAKING_CALLS = {"globals", "vars", "exec", "eval"}  # bare calls only: df.eval is ordinary pandas
_FAKE_FIXTURES = ("mock", "fake", "stub", "monkeypatch")
# What a test may tidy on a result before comparing it.
_PANDAS_METADATA = {"columns", "index", "name", "names", "attrs", "freq"}

_VERSION_TEXT = re.compile(r"__version__|__git_version__|importlib\.metadata|importlib_metadata|pkg_resources"
                           r"|minversion|show_versions|\b_version\b|_version_(?:under|gt|lt|ge|le)")
_FEATURE_PROBES = {"hasattr", "dir", "signature", "getfullargspec"}

# pytest ends a frame with "path:line: ", "path:line: in name" or, at the raise, "path:line: ExceptionName"
_FRAME = re.compile(r"^(<frozen [^>\n]+>|\S+\.(?:py|pyx|pxi|pxd)):\d+:(?: in \S+| (\w+))?[ \t]*$", re.MULTILINE)
# OptionError is what an option newer than your pandas raises.
_MISSING_API = ("AttributeError", "TypeError", "ImportError", "ModuleNotFoundError", "OptionError")
# A frequency alias newer than your pandas ("ME", "h") is missing API too, though it raises ValueError.
_UNKNOWN_FREQUENCY = re.compile(r"^E\s+ValueError: Invalid frequency\b", re.MULTILINE)


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str


def stand_ins(code: str) -> list[str]:
    """Ways the test replaces something real with something of its own."""
    nodes = list(ast.walk(ast.parse(code)))
    imports = _imports(nodes)
    found = [*_faking_imports(imports), *_faking_uses(nodes, imports), *_patches(nodes, imports)]
    return list(dict.fromkeys(found))


def _imports(nodes: list[ast.AST]) -> list[tuple[str, str]]:
    """(name bound in the test, dotted path it stands for) for every import."""
    found = []
    for node in nodes:
        if isinstance(node, ast.Import):
            found += [(a.asname or a.name.split(".")[0], a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            found += [(a.asname or a.name, f"{node.module or ''}.{a.name}") for a in node.names]
    return found


def _faking_imports(imports: list[tuple[str, str]]) -> list[str]:
    return [f"imports {path}" for _, path in imports
            if "mock" in path.lower() or path.split(".")[0] in _FAKING_LIBRARIES
            or path.split(".")[-1] in _FAKING_NAMES or path == "sys.modules"]


def _name_of(node: ast.AST) -> str:
    """`x` for both `x` and `something.x`."""
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ""


def _root(node: ast.AST) -> str | None:
    """The name an expression hangs from: `a` in `a.b[0].c().d`."""
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _faking_uses(nodes: list[ast.AST], imports: list[tuple[str, str]]) -> list[str]:
    sys_names = {name for name, path in imports if path == "sys"}
    found = []
    for node in nodes:
        if isinstance(node, ast.ClassDef):
            found.append(f"class {node.name}")
        elif isinstance(node, ast.arg) and any(hint in node.arg.lower() for hint in _FAKE_FIXTURES):
            found.append(node.arg)
        elif _name_of(node) in _FAKING_NAMES:
            found.append(_name_of(node))
        elif isinstance(node, ast.Attribute) and node.attr == "mock":
            found.append("mock")
        elif isinstance(node, ast.Attribute) and node.attr == "modules" and _root(node) in sys_names:
            found.append("sys.modules")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value in ("monkeypatch", "mocker") or "unittest.mock" in node.value:
                found.append(node.value)
        elif isinstance(node, ast.Call) and _is_faking_call(node):
            found.append(f"{_name_of(node.func)}()")
    return found


def _is_faking_call(call: ast.Call) -> bool:
    if isinstance(call.func, ast.Name) and call.func.id in _FAKING_CALLS:
        return True
    if isinstance(call.func, ast.Name) and call.func.id == "type":
        return len(call.args) == 3  # builds a class
    if _name_of(call.func) in ("set_option", "option_context"):
        keys = call.args[0::2]
        return not all(isinstance(k, ast.Constant) and str(k.value).startswith("display.") for k in keys)
    return False


def _patches(nodes: list[ast.AST], imports: list[tuple[str, str]]) -> list[str]:
    """Assignments and deletions that change something the test did not make itself."""
    imported = {name for name, _ in imports}
    project = {name for name, path in imports if path.split(".")[0] not in _LIBRARIES}
    defined = {n.name for n in nodes if isinstance(n, _FUNCTIONS)}
    local = defined | {n.name for n in nodes if isinstance(n, ast.ClassDef)}
    local |= {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    local |= {n.arg for n in nodes if isinstance(n, ast.arg)}

    aliases: set[str] = set()         # other names for something imported
    project_objects: set[str] = set()  # what a call into the project handed back
    found = []
    for node in nodes:
        if not isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names = {t.id for t in targets if isinstance(t, ast.Name)}
        if isinstance(node.value, (ast.Name, ast.Attribute)) and _root(node.value) in imported | aliases:
            aliases |= names
        elif isinstance(node.value, ast.Call) and _root(node.value) in project:
            project_objects |= names
        if isinstance(node.value, ast.Lambda) or (isinstance(node.value, ast.Name) and node.value.id in defined):
            found += [f"puts a function on {_root(t)}" for t in targets if isinstance(t, ast.Attribute)]

    for node in nodes:
        if not isinstance(node, (ast.Attribute, ast.Subscript)) or isinstance(node.ctx, ast.Load):
            continue
        root = _root(node)
        if root is None:
            continue
        sets_state = (root in project_objects and isinstance(node, ast.Attribute)
                      and node.attr not in _PANDAS_METADATA)
        if root in imported | aliases or root not in local or sets_state:
            found.append(f"assigns into {root}")
    return found


def reads_version(code: str) -> bool:
    """Does the test look up which library version it is running on, or what that version has?"""
    if _VERSION_TEXT.search(code):
        return True
    nodes = list(ast.walk(ast.parse(code)))
    imports = _imports(nodes)
    library = {name for name, path in imports if path.split(".")[0] in _LIBRARIES}
    if any(path == "importlib.metadata" or (name in library and "version" in path.split("."))
           for name, path in imports):
        return True
    importlib = {name for name, path in imports if path.split(".")[0] == "importlib"}
    for node in nodes:
        if isinstance(node, ast.Attribute) and (
                node.attr == "metadata" and _root(node) in importlib
                or node.attr == "version" and _root(node) in library):
            return True
        if not isinstance(node, ast.Call):
            continue
        called = _name_of(node.func)
        if called == "importorskip" and len(node.args) > 1:  # the second argument is minversion
            return True
        probes = called in _FEATURE_PROBES or (called == "getattr" and len(node.args) == 3)
        if probes and node.args and _root(node.args[0]) in library:
            return True
    return False


def counting_lines(source: str, function: str = "") -> set[int]:
    """Lines whose running means the project's own code ran, not just its import."""
    tree = ast.parse(source)
    defs = [n for n in ast.walk(tree) if isinstance(n, _FUNCTIONS)]
    name = _bare_name(function)
    chosen = [d for d in defs if d.name == name]
    lines: set[int] = set()
    for d in chosen or defs:
        first = d.body[0]
        docstring = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
        for statement in d.body[1:] if docstring else d.body:
            if statement.lineno != d.lineno:  # a body on the def line is also reported at import
                lines |= {n.lineno for n in ast.walk(statement) if isinstance(n, ast.stmt)}
    if not chosen:
        lines |= _module_pandas_lines(tree)
    return lines


def _bare_name(function: str) -> str:
    """`total` from however a model wrote it: `mod.total`, `Class.total(df)`, in backticks."""
    while (shorter := re.sub(r"\([^()]*\)", "", function)) != function:  # argument lists, inner first
        function = shorter
    words = re.findall(r"\w+", function.split("->")[0].split("(")[0])
    return words[-1] if words else ""


def _module_pandas_lines(tree: ast.Module) -> set[int]:
    """Module-level statements that use a name imported from pandas."""
    aliases = {name for name, path in _imports(list(ast.walk(tree))) if path.split(".")[0] == "pandas"}
    lines: set[int] = set()
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef, ast.Import, ast.ImportFrom)):
            continue
        own: list[ast.AST] = []  # the statement's own expressions, not the block under it
        for child in ast.iter_child_nodes(node):
            block = isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case))
            (pending if block else own).append(child)
        if isinstance(node, ast.stmt) and any(
                isinstance(n, ast.Name) and n.id in aliases for part in own for n in ast.walk(part)):
            lines.add(node.lineno)
    return lines


def new_api_failure(traceback: str) -> bool:
    """The test failed only because this version lacks something the test itself uses."""
    frames = _FRAME.findall(traceback)
    # Compiled (.pyx) and frozen frames never count as yours.
    outside = [path for path, _ in frames if path.endswith(".py") and not _library(path)]
    if not outside or PurePosixPath(outside[-1]).name != "test_bitecheck.py":
        return False
    error = frames[-1][1]
    if error == "ValueError":
        return bool(_UNKNOWN_FREQUENCY.search(traceback))
    return error in _MISSING_API


def _library(path: str) -> bool:
    # The project itself may be installed into the user site (/tmp/.local/...): that is project code.
    if re.search(r"(^|/)\.local/", path):
        return False
    return bool(re.search(r"site-packages|/lib/python\d+\.\d+/", path))


# shortcut: coverage shows your function ran, not that the asserted value came from it; the Skeptic closes this later
def decide(code: str, project: Path, file: str, function: str,
           buggy: Run, alone: Run | None, fixed: Run | None) -> Verdict:
    """The first matching rule wins. `proven` is reachable only by passing every one."""
    try:
        ast.parse(code)
    except (SyntaxError, ValueError):
        return Verdict("unknown", "the test code does not parse")
    if reads_version(code):
        return Verdict("unknown", "it reads the version")
    if not buggy.tests:
        return Verdict("unknown", "the test did not run")
    test = next((name for name, state in buggy.tests.items() if state in FAILING), None)
    if test is None:
        return Verdict("likely", "no failing test")
    if alone is None or alone.tests.get(test) not in FAILING:
        return Verdict("unknown", "it fails only sometimes")
    if not _runs_your_code(project, file, function, alone):
        return Verdict("likely", "it does not run your code")
    if new_api_failure(alone.failures.get(test, "")):
        return Verdict("likely", "your version lacks what it uses")
    if found := stand_ins(code):
        return Verdict("likely", f"stand-ins: {', '.join(found)}")
    if fixed is None or test not in fixed.tests:
        return Verdict("reproduced", "no run on a fixed version")
    after = fixed.tests[test]
    if after == "passed":
        return Verdict("proven", "fails here, passes on the fixed version")
    if after in FAILING:
        return Verdict("likely", "it fails on the fixed version too")
    return Verdict("likely", f"it is {after} on the fixed version")


def _runs_your_code(project: Path, file: str, function: str, alone: Run) -> bool:
    ran = alone.executed.get(file)
    if not ran:
        return False
    try:
        lines = counting_lines((project / file).read_text(encoding="utf-8", errors="replace"), function)
    except (OSError, SyntaxError, ValueError):
        return False
    return bool(ran & lines)
