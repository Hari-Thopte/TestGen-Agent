"""Static inspection utilities for supported Python modules."""

from __future__ import annotations

import ast
import builtins
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Well-known I/O-heavy namespaces / callables to flag for mocking (conservative)
_MOCK_TARGETS: frozenset[str] = frozenset(
    {
        "open",
        "requests",
        "httpx",
        "urllib",
        "urllib2",
        "http",
        "os.path",
        "os.environ",
        "os.getenv",
        "os.listdir",
        "os.walk",
        "os.makedirs",
        "os.remove",
        "os.rename",
        "subprocess",
        "shutil",
        "datetime.now",
        "datetime.today",
        "time.sleep",
        "time.time",
        "random",
        "uuid",
        "socket",
        "smtplib",
        "logging",
        "print",
    }
)

_BUILTIN_NAMES: frozenset[str] = frozenset(dir(builtins))


@dataclass(frozen=True)
class FunctionInfo:
    name: str
    parameters: list[str]
    required_parameters: list[str]
    annotations: dict[str, str]
    return_annotation: str | None
    docstring: str | None
    source: str
    start_line: int
    end_line: int
    branches: list[int]
    return_lines: list[int]
    raise_lines: list[int]
    # NEW: class context (None for module-level functions)
    class_name: str | None = None
    # NEW: mock dependencies detected in the function body
    mock_deps: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ClassInfo:
    """Metadata for a top-level public class extracted from a module."""

    name: str
    docstring: str | None
    methods: list[FunctionInfo]
    init_params: list[str]          # required __init__ parameter names (excl. self)
    init_annotations: dict[str, str]


def _annotation_text(node: ast.expr | None) -> str | None:
    return ast.unparse(node) if node is not None else None


def _extract_function(node: ast.FunctionDef | ast.AsyncFunctionDef, source: str, class_name: str | None = None) -> FunctionInfo:
    positional = [*node.args.posonlyargs, *node.args.args]
    defaults_start = len(positional) - len(node.args.defaults)
    required = [argument.arg for index, argument in enumerate(positional) if index < defaults_start]
    parameters = [argument.arg for argument in positional]
    parameters.extend(argument.arg for argument in node.args.kwonlyargs)
    required.extend(
        argument.arg
        for argument, default in zip(node.args.kwonlyargs, node.args.kw_defaults)
        if default is None
    )
    # Strip 'self' / 'cls' for class methods
    if class_name and parameters and parameters[0] in ("self", "cls"):
        parameters = parameters[1:]
        required = [r for r in required if r not in ("self", "cls")]
    annotations = {
        argument.arg: _annotation_text(argument.annotation) or ""
        for argument in [*positional, *node.args.kwonlyargs]
        if argument.annotation is not None and argument.arg not in ("self", "cls")
    }
    descendants = list(ast.walk(node))
    func_source = ast.get_source_segment(source, node) or ""
    mock_deps = _detect_mock_deps(node)
    return FunctionInfo(
        name=node.name,
        parameters=parameters,
        required_parameters=required,
        annotations=annotations,
        return_annotation=_annotation_text(node.returns),
        docstring=ast.get_docstring(node),
        source=func_source,
        start_line=node.lineno,
        end_line=node.end_lineno or node.lineno,
        branches=sorted(item.lineno for item in descendants if isinstance(item, (ast.If, ast.For, ast.While, ast.IfExp, ast.Match))),
        return_lines=sorted(item.lineno for item in descendants if isinstance(item, ast.Return)),
        raise_lines=sorted(item.lineno for item in descendants if isinstance(item, ast.Raise)),
        class_name=class_name,
        mock_deps=mock_deps,
    )


def _detect_mock_deps(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Return conservative list of external attributes that likely need mocking."""
    found: list[str] = []
    seen: set[str] = set()
    for child in ast.walk(node):
        target: str | None = None
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Attribute):
                # e.g. requests.get, os.path.exists
                try:
                    full = ast.unparse(child.func)
                    root = full.split(".")[0]
                    if root in _MOCK_TARGETS or full in _MOCK_TARGETS:
                        target = full
                except Exception:
                    pass
            elif isinstance(child.func, ast.Name):
                if child.func.id in _MOCK_TARGETS and child.func.id not in _BUILTIN_NAMES:
                    target = child.func.id
        if target and target not in seen:
            seen.add(target)
            found.append(target)
    return found


def analyze_module(path: str | Path) -> tuple[str, list[FunctionInfo]]:
    """Return source and metadata for public, top-level functions in *path*.

    Also returns class methods flattened into FunctionInfo with class_name set,
    but callers that only use the 2-tuple API are unaffected.
    """
    module_path = Path(path).resolve()
    source = module_path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(module_path))
    except SyntaxError as e:
        raise ValueError(f"Syntax error in module: {e}") from e
    functions: list[FunctionInfo] = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            functions.append(_extract_function(node, source))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            for item in node.body:
                if (
                    isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not item.name.startswith("_")
                ):
                    functions.append(_extract_function(item, source, class_name=node.name))

    return source, functions


def analyze_module_full(path: str | Path) -> tuple[str, list[FunctionInfo], list[ClassInfo]]:
    """Extended version that also returns ClassInfo objects."""
    module_path = Path(path).resolve()
    source = module_path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(module_path))
    except SyntaxError as e:
        raise ValueError(f"Syntax error in module: {e}") from e
    functions: list[FunctionInfo] = []
    classes: list[ClassInfo] = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            functions.append(_extract_function(node, source))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            methods: list[FunctionInfo] = []
            init_params: list[str] = []
            init_annotations: dict[str, str] = {}
            for item in node.body:
                if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if item.name == "__init__":
                    positional = [*item.args.posonlyargs, *item.args.args]
                    defaults_start = len(positional) - len(item.args.defaults)
                    init_params = [
                        a.arg for i, a in enumerate(positional)
                        if a.arg != "self" and i < defaults_start
                    ]
                    init_annotations = {
                        a.arg: _annotation_text(a.annotation) or ""
                        for a in positional if a.arg != "self" and a.annotation
                    }
                elif not item.name.startswith("_"):
                    fi = _extract_function(item, source, class_name=node.name)
                    methods.append(fi)
                    functions.append(fi)
            classes.append(ClassInfo(
                name=node.name,
                docstring=ast.get_docstring(node),
                methods=methods,
                init_params=init_params,
                init_annotations=init_annotations,
            ))

    return source, functions, classes


def analysis_as_dict(path: str | Path) -> dict[str, object]:
    source, functions, classes = analyze_module_full(path)
    return {
        "source_lines": len(source.splitlines()),
        "functions": [asdict(function) for function in functions],
        "classes": [{"name": c.name, "methods": [m.name for m in c.methods]} for c in classes],
    }
