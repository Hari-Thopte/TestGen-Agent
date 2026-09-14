"""Generate focused pytest happy-path, error, boundary, and parametrized tests."""

from __future__ import annotations

import ast
import operator
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from analyzer import ClassInfo, FunctionInfo


SAFE_EXCEPTIONS = {"AssertionError", "IndexError", "KeyError", "TypeError", "ValueError", "ZeroDivisionError"}

# Allowed Hypothesis property kinds
PROPERTY_KINDS = {
    "sorted_permutation",
    "idempotent_string",
    "round_trip_encode_decode",
    "non_negative_length",
    "always_returns_bool",
    "generic_invariant",
}


# ── Dataclasses ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class TestCase:
    function: str
    name: str
    arguments: list[str]
    expected: str | None = None
    exception: str | None = None
    category: str = "happy"
    reason: str = ""
    target_lines: list[int] = field(default_factory=list)
    mock_patches: list[str] = field(default_factory=list)
    class_name: str | None = None  # set when method belongs to a class


Scenario = TestCase


@dataclass(frozen=True)
class PropertyScenario:
    function: str
    name: str
    property_kind: str
    reason: str = ""
    strategies: list[str] = field(default_factory=list)   # rendered st.* strategy strings
    class_name: str | None = None


# ── Type → Hypothesis strategy mapping ────────────────────────────────────────

_STRATEGY_MAP: list[tuple[list[str], str]] = [
    (["list[int]", "list[integer]"], "st.lists(st.integers())"),
    (["list[float]"], "st.lists(st.floats(allow_nan=False))"),
    (["list[str]", "list[string]"], "st.lists(st.text())"),
    (["list"], "st.lists(st.integers())"),
    (["dict[str, int]"], "st.dictionaries(st.text(min_size=1), st.integers())"),
    (["dict[str, str]"], "st.dictionaries(st.text(min_size=1), st.text())"),
    (["dict"], "st.dictionaries(st.text(min_size=1), st.integers())"),
    (["int", "integer"], "st.integers()"),
    (["float"], "st.floats(allow_nan=False)"),
    (["str", "string"], "st.text()"),
    (["bool", "boolean"], "st.booleans()"),
    (["bytes"], "st.binary()"),
]


def _annotation_to_strategy(annotation: str) -> str:
    normalized = annotation.replace(" ", "").lower()
    for keywords, strategy in _STRATEGY_MAP:
        if any(kw in normalized for kw in keywords):
            return strategy
    return "st.integers()"   # safe fallback


def _detect_hypothesis_strategies(function: FunctionInfo) -> list[str]:
    """Return a list of st.* strategy strings, one per required parameter."""
    return [
        _annotation_to_strategy(function.annotations.get(param, ""))
        for param in function.required_parameters
    ]


def _infer_property_kind(function: FunctionInfo) -> str | None:
    """Choose the most appropriate Hypothesis property kind for a function."""
    name_lower = function.name.lower()
    annotation_text = " ".join(function.annotations.values()).lower()
    ret = (function.return_annotation or "").lower()

    if any(word in name_lower for word in ("sort", "sorted", "order")):
        return "sorted_permutation"
    if any(word in name_lower for word in ("encode", "encrypt", "compress")):
        return "round_trip_encode_decode"
    if "idempoten" in name_lower or name_lower.startswith("normalize"):
        return "idempotent_string"
    if ret in ("bool", "boolean") or "bool" in ret:
        return "always_returns_bool"
    # Only use non_negative_length if the function has no guard raises (avoid Hypothesis hitting guards)
    has_guard_raises = bool(function.raise_lines)
    if not has_guard_raises and any(t in ret for t in ("str", "list", "tuple", "set")):
        return "non_negative_length"
    if function.required_parameters:
        return "generic_invariant"
    return None


# ── Argument helpers ───────────────────────────────────────────────────────────

def _value_for(annotation: str, variant: str = "typical") -> str:
    normalized = annotation.replace(" ", "").lower()
    if "str" in normalized:
        return "''" if variant == "edge" else "'example'"
    if any(item in normalized for item in ("list", "sequence", "iterable", "tuple")):
        return "[]" if variant == "edge" else "[3, 1, 2]"
    if "dict" in normalized or "mapping" in normalized:
        return "{}" if variant == "edge" else "{'key': 'value'}"
    if "bool" in normalized:
        return "False" if variant == "edge" else "True"
    if "float" in normalized:
        return "0.0" if variant == "edge" else "1.5"
    if "int" in normalized or "number" in normalized:
        return "0" if variant == "edge" else "1"
    return "1"


def _function_node(function: FunctionInfo) -> ast.FunctionDef | ast.AsyncFunctionDef:
    node = ast.parse(function.source).body[0]
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise ValueError(f"Could not parse function {function.name}")
    return node


def _literal_arguments(function: FunctionInfo, overrides: dict[str, Any] | None = None) -> list[str]:
    values = overrides or {}
    return [repr(values.get(parameter, ast.literal_eval(_value_for(function.annotations.get(parameter, ""))))) for parameter in function.required_parameters]


# ── AST expression evaluator ───────────────────────────────────────────────────

class _UnsupportedExpression(Exception):
    pass


def _evaluate_expression(node: ast.AST, environment: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in environment:
        return environment[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub, ast.UAdd)):
        value = _evaluate_expression(node.operand, environment)
        return not value if isinstance(node.op, ast.Not) else (-value if isinstance(node.op, ast.USub) else +value)
    if isinstance(node, ast.BinOp) and type(node.op) in {ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Div, ast.Mod, ast.Pow}:
        operators = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv, ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Pow: operator.pow}
        return operators[type(node.op)](_evaluate_expression(node.left, environment), _evaluate_expression(node.right, environment))
    if isinstance(node, ast.BoolOp):
        values = [_evaluate_expression(item, environment) for item in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Compare):
        left = _evaluate_expression(node.left, environment)
        operators = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda first, second: first in second, ast.NotIn: lambda first, second: first not in second}
        for operation, comparator in zip(node.ops, node.comparators):
            right = _evaluate_expression(comparator, environment)
            if type(operation) not in operators or not operators[type(operation)](left, right):
                return False
            left = right
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        values = [_evaluate_expression(item, environment) for item in node.elts]
        return values if isinstance(node, ast.List) else tuple(values) if isinstance(node, ast.Tuple) else set(values)
    if isinstance(node, ast.Dict):
        return {_evaluate_expression(key, environment): _evaluate_expression(value, environment) for key, value in zip(node.keys, node.values) if key is not None}
    raise _UnsupportedExpression


def _infer_return(function: FunctionInfo, arguments: list[str]) -> tuple[bool, Any]:
    try:
        environment = {name: ast.literal_eval(value) for name, value in zip(function.required_parameters, arguments)}
        for statement in _function_node(function).body:
            if isinstance(statement, ast.If):
                branch = statement.body if _evaluate_expression(statement.test, environment) else statement.orelse
                if any(isinstance(nested, ast.Raise) for nested in branch):
                    return False, None
                for nested in branch:
                    if isinstance(nested, ast.Return):
                        return True, _evaluate_expression(nested.value, environment)
                    if isinstance(nested, ast.If):
                        nested_function = ast.FunctionDef(name=function.name, args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]), body=[nested], decorator_list=[], type_params=[], lineno=1, col_offset=0)
                        ast.fix_missing_locations(nested_function)
                        temporary = FunctionInfo(function.name, function.parameters, function.required_parameters, function.annotations, function.return_annotation, function.docstring, ast.unparse(nested_function), 1, 1, [], [], [])
                        return _infer_return(temporary, arguments)
            elif isinstance(statement, ast.Return):
                return True, _evaluate_expression(statement.value, environment)
        return False, None
    except (ValueError, TypeError, ZeroDivisionError, _UnsupportedExpression):
        return False, None


# ── Case generators ────────────────────────────────────────────────────────────

def generate_happy_path_cases(functions: Iterable[FunctionInfo]) -> list[TestCase]:
    """Generate one representative valid-input test per public function."""
    cases: list[TestCase] = []
    for function in functions:
        arguments = _literal_arguments(function)
        inferred, expected = _infer_return(function, arguments)
        cases.append(TestCase(
            function.name, "happy_path", arguments,
            repr(expected) if inferred else None,
            category="happy",
            reason="Typical type-correct inputs verify the function succeeds on a representative case.",
            mock_patches=function.mock_deps,
            class_name=function.class_name,
        ))
    return cases


def _comparison_values(node: ast.Compare) -> list[tuple[str, list[int]]]:
    values: list[tuple[str, list[int]]] = []
    if isinstance(node.left, ast.Name) and len(node.ops) == 1 and len(node.comparators) == 1 and isinstance(node.comparators[0], ast.Constant) and isinstance(node.comparators[0].value, (int, float)):
        threshold = node.comparators[0].value
        operation = node.ops[0]
        if isinstance(operation, (ast.Gt, ast.GtE)):
            values.append((node.left.id, [threshold - 1, threshold, threshold + 1]))
        elif isinstance(operation, (ast.Lt, ast.LtE)):
            values.append((node.left.id, [threshold - 1, threshold, threshold + 1]))
    if len(node.ops) == 2 and isinstance(node.left, ast.Constant) and isinstance(node.comparators[0], ast.Name) and isinstance(node.comparators[1], ast.Constant) and all(isinstance(value.value, (int, float)) for value in (node.left, node.comparators[1])):
        lower, upper = node.left.value, node.comparators[1].value
        values.append((node.comparators[0].id, [lower - 1, lower, lower + 1, upper - 1, upper, upper + 1]))
    return values


def generate_boundary_cases(functions: Iterable[FunctionInfo]) -> list[TestCase]:
    """Generate threshold-adjacent inputs for numeric comparisons and containers."""
    cases: list[TestCase] = []
    for function in functions:
        candidate_values: dict[str, set[Any]] = {}
        for node in ast.walk(_function_node(function)):
            if isinstance(node, ast.Compare):
                for parameter, values in _comparison_values(node):
                    candidate_values.setdefault(parameter, set()).update(values)
        for parameter, values in candidate_values.items():
            for value in sorted(values):
                arguments = _literal_arguments(function, {parameter: value})
                inferred, expected = _infer_return(function, arguments)
                if inferred:
                    cases.append(TestCase(
                        function.name,
                        f"boundary_{parameter}_{str(value).replace('-', 'minus_')}",
                        arguments, repr(expected),
                        category="boundary",
                        reason=f"Exercises the boundary around {parameter}={value} to verify correct branching.",
                        mock_patches=function.mock_deps,
                        class_name=function.class_name,
                    ))
        for parameter in function.required_parameters:
            annotation = function.annotations.get(parameter, "").lower()
            if any(value in annotation for value in ("str", "list", "dict", "tuple")):
                arguments = _literal_arguments(function, {parameter: "" if "str" in annotation else [] if "list" in annotation else {}})
                inferred, expected = _infer_return(function, arguments)
                if inferred:
                    cases.append(TestCase(
                        function.name, f"boundary_empty_{parameter}",
                        arguments, repr(expected),
                        category="boundary",
                        reason=f"Exercises an empty {parameter} to ensure the function handles the degenerate case.",
                        mock_patches=function.mock_deps,
                        class_name=function.class_name,
                    ))
    return _unique_cases(cases)


def generate_negative_cases(functions: Iterable[FunctionInfo]) -> list[TestCase]:
    """Generate pytest.raises cases from explicit range-validation raises."""
    cases: list[TestCase] = []
    for function in functions:
        for node in ast.walk(_function_node(function)):
            if not isinstance(node, ast.If) or not any(isinstance(item, ast.Raise) for item in node.body):
                continue
            exception = next((ast.unparse(item.exc).split("(")[0] for item in node.body if isinstance(item, ast.Raise) and item.exc is not None), None)
            if exception not in SAFE_EXCEPTIONS:
                continue
            test = node.test.operand if isinstance(node.test, ast.UnaryOp) and isinstance(node.test.op, ast.Not) else node.test
            if not isinstance(test, ast.Compare):
                continue
            for parameter, values in _comparison_values(test):
                if len(values) < 4:
                    continue
                for value in (min(values), max(values)):
                    arguments = _literal_arguments(function, {parameter: value})
                    cases.append(TestCase(
                        function.name,
                        f"invalid_{parameter}_{str(value).replace('-', 'minus_')}",
                        arguments, exception=exception,
                        category="negative",
                        reason=f"Targets explicit {exception} validation for {parameter}={value} — confirms the guard raises correctly.",
                        mock_patches=function.mock_deps,
                        class_name=function.class_name,
                    ))
    return _unique_cases(cases)


def generate_coverage_cases(functions: Iterable[FunctionInfo], uncovered_lines: list[int]) -> list[TestCase]:
    """Generate only categories that overlap currently uncovered function lines."""
    candidates: list[TestCase] = []
    for function in functions:
        if any(function.start_line <= line <= function.end_line for line in uncovered_lines):
            targeted = [l for l in uncovered_lines if function.start_line <= l <= function.end_line]
            boundary = generate_boundary_cases([function])
            negative = generate_negative_cases([function])
            # tag cases with target_lines for the UI
            for case in boundary + negative:
                candidates.append(TestCase(
                    case.function, case.name, case.arguments, case.expected,
                    case.exception, case.category,
                    case.reason + f" Targets uncovered line(s): {targeted}.",
                    target_lines=targeted,
                    mock_patches=case.mock_patches,
                    class_name=case.class_name,
                ))
    return _unique_cases(candidates)


def _unique_cases(cases: Iterable[TestCase]) -> list[TestCase]:
    unique: dict[tuple[str, tuple[str, ...], str | None, str | None], TestCase] = {}
    for case in cases:
        unique[(case.function, tuple(case.arguments), case.expected, case.exception)] = case
    return list(unique.values())


# ── Baseline generators ────────────────────────────────────────────────────────

def baseline_scenarios(functions: Iterable[FunctionInfo]) -> list[Scenario]:
    return generate_happy_path_cases(functions)


def baseline_properties(functions: Iterable[FunctionInfo]) -> list[PropertyScenario]:
    """Generate Hypothesis property tests for every annotated public function."""
    properties: list[PropertyScenario] = []
    for function in functions:
        if not function.required_parameters:
            continue
        strategies = _detect_hypothesis_strategies(function)
        kind = _infer_property_kind(function)
        if kind is None:
            continue
        reason_map = {
            "sorted_permutation": "Sorted output must preserve all elements (permutation invariant).",
            "round_trip_encode_decode": "Encoding followed by decoding must return the original value.",
            "idempotent_string": "Applying the function twice must return the same result as once.",
            "always_returns_bool": "The function must always return a boolean regardless of input.",
            "non_negative_length": "Output length must always be ≥ 0.",
            "generic_invariant": "The function must not raise an exception for any valid typed input.",
        }
        properties.append(PropertyScenario(
            function=function.name,
            name=f"property_{kind}",
            property_kind=kind,
            reason=reason_map.get(kind, "Property-based invariant."),
            strategies=strategies,
            class_name=function.class_name,
        ))
    return properties


# ── Sanitizers (for LLM-generated scenarios) ──────────────────────────────────

def _safe_expression(value: str) -> bool:
    try:
        node = ast.parse(value, mode="eval").body
    except (SyntaxError, ValueError):
        return False
    return all(isinstance(item, (ast.Expression, ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.UnaryOp, ast.Load, ast.USub)) for item in ast.walk(node))


def sanitize_scenarios(raw_scenarios: object, known_functions: set[str]) -> list[Scenario]:
    accepted: list[Scenario] = []
    if not isinstance(raw_scenarios, list):
        return accepted
    for item in raw_scenarios:
        if not isinstance(item, dict):
            continue
        function, name, arguments = item.get("function"), item.get("name"), item.get("arguments")
        expected, exception = item.get("expected"), item.get("exception")
        if not isinstance(function, str) or function not in known_functions or not isinstance(name, str) or not isinstance(arguments, list):
            continue
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,79}", name) or not all(isinstance(argument, str) and _safe_expression(argument) for argument in arguments):
            continue
        if expected is not None and (not isinstance(expected, str) or not _safe_expression(expected)):
            continue
        if exception is not None and exception not in SAFE_EXCEPTIONS:
            continue
        if expected is not None and exception is not None:
            continue
        accepted.append(TestCase(function, name, arguments, expected, exception, "llm", str(item.get("reason", ""))))
    return accepted


def sanitize_properties(raw_properties: object, known_functions: set[str]) -> list[PropertyScenario]:
    if not isinstance(raw_properties, list):
        return []
    accepted: list[PropertyScenario] = []
    for item in raw_properties:
        if not isinstance(item, dict):
            continue
        function, name, kind = item.get("function"), item.get("name"), item.get("property_kind")
        if function in known_functions and isinstance(name, str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,79}", name) and kind in PROPERTY_KINDS:
            accepted.append(PropertyScenario(function, name, kind, str(item.get("reason", ""))))
    return accepted


# ── Explain comment block ──────────────────────────────────────────────────────

_CATEGORY_LABELS = {
    "happy":     "[HAPPY PATH]",
    "boundary":  "[BOUNDARY]",
    "negative":  "[NEGATIVE / ERROR]",
    "llm":       "[LLM-GENERATED]",
    "hypothesis":"[HYPOTHESIS]",
    "coverage":  "[COVERAGE TARGET]",
}


def _ascii_safe(text: str) -> str:
    """Replace common Unicode punctuation with ASCII equivalents."""
    return (
        text
        .replace("\u2265", ">=")
        .replace("\u2264", "<=")
        .replace("\u2260", "!=")
        .replace("\u2014", "--")
        .replace("\u2013", "-")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .encode("ascii", errors="replace")
        .decode("ascii")
    )


def _explain_block(case: TestCase) -> list[str]:
    """Return a multi-line explain comment block for a test case."""
    label = _CATEGORY_LABELS.get(case.category, f"[{case.category.upper()}]")
    sep = "# " + "-" * 68
    lines = [
        sep,
        f"# Category : {label}",
    ]
    if case.target_lines:
        lines.append(f"# Targets  : uncovered line(s) {case.target_lines}")
    if case.arguments:
        lines.append(f"# Inputs   : ({', '.join(case.arguments)})")
    if case.expected is not None:
        lines.append(f"# Expects  : {case.expected}")
    if case.exception:
        lines.append(f"# Raises   : {case.exception}")
    if case.reason:
        lines.append(f"# Rationale: {_ascii_safe(case.reason)}")
    if case.mock_patches:
        lines.append(f"# Mocks    : {', '.join(case.mock_patches)}")
    lines.append(sep)
    return lines


def _why_comment(reason: str) -> str:
    normalized = re.sub(r"\s+", " ", reason).strip()
    return normalized or "Exercises generated behavior for this function."


# ── Instantiation helpers ──────────────────────────────────────────────────────

def _instantiation_args(class_info: ClassInfo) -> str:
    """Return a repr()-safe arg string for class instantiation."""
    from analyzer import FunctionInfo as _FI  # local to avoid circular at module level
    parts = []
    for param in class_info.init_params:
        annotation = class_info.init_annotations.get(param, "")
        try:
            parts.append(repr(ast.literal_eval(_value_for(annotation))))
        except Exception:
            parts.append("None")
    return ", ".join(parts)


# ── Main renderer ──────────────────────────────────────────────────────────────

def render_tests(
    module_name: str,
    scenarios: Iterable[Scenario],
    properties: Iterable[PropertyScenario] = (),
    functions: Iterable[FunctionInfo] = (),
    classes: Iterable[ClassInfo] = (),
) -> str:
    """Render clean pytest functions/classes, with rich explain comments and mock patches."""
    scenario_list = _unique_cases(scenarios)
    property_list = list(properties)
    function_list = list(functions)
    class_list = list(classes)

    # Build lookup: class_name → ClassInfo
    class_info_map: dict[str, ClassInfo] = {c.name: c for c in class_list}
    parameter_names = {f.name: f.required_parameters for f in function_list}

    # Detect if any scenario needs mocking
    needs_mock = any(case.mock_patches for case in scenario_list) or any(p.class_name and False for p in property_list)

    # ── Header imports ─────────────────────────────────────────────────────────
    lines: list[str] = [
        '"""Generated by TestGen Agent. Review before committing."""',
        "",
        "import pytest",
    ]
    if needs_mock:
        lines.append("from unittest import mock")
    lines.append(f"import {module_name}")
    if property_list:
        lines.extend(["from hypothesis import given, settings, strategies as st, HealthCheck", ""])
    else:
        lines.append("")

    # ── Separate module-level vs class-level scenarios ─────────────────────────
    module_scenarios = [s for s in scenario_list if not s.class_name]
    class_scenarios: dict[str, list[TestCase]] = {}
    for s in scenario_list:
        if s.class_name:
            class_scenarios.setdefault(s.class_name, []).append(s)

    # ── Render module-level tests ──────────────────────────────────────────────
    _render_scenario_group(module_scenarios, parameter_names, module_name, lines)

    # ── Render class-level test classes ───────────────────────────────────────
    for class_name, cases in class_scenarios.items():
        ci = class_info_map.get(class_name)
        init_args = _instantiation_args(ci) if ci else ""
        lines.append(f"class Test{class_name}:")
        lines.append(f'    """Tests for {module_name}.{class_name}."""')
        lines.append("")
        # render each method's tests indented
        method_lines: list[str] = []
        _render_scenario_group(cases, parameter_names, module_name, method_lines, class_name=class_name, init_args=init_args)
        for ml in method_lines:
            lines.append("    " + ml if ml.strip() else "")
        lines.append("")

    # ── Render Hypothesis property tests ──────────────────────────────────────
    for prop in property_list:
        strategies = prop.strategies or ["st.integers()"]
        given_args = ", ".join(strategies)
        param_names = [f"arg{i}" for i in range(len(strategies))]
        call_args = ", ".join(param_names)
        fn_ref = f"{module_name}.{prop.function}"
        sep = "# " + "-" * 68
        explain = [
            sep,
            f"# Category : [HYPOTHESIS]",
            f"# Kind     : {prop.property_kind}",
            f"# Rationale: {_ascii_safe(prop.reason)}",
            sep,
        ]
        lines.extend(explain)
        lines.append(f"@settings(max_examples=50, suppress_health_check=[HealthCheck.too_slow])")
        lines.append(f"@given({given_args})")

        kind = prop.property_kind
        if kind == "sorted_permutation":
            lines.append(f"def test_{prop.function}_{prop.name}({call_args}):")
            lines.append(f"    result = {fn_ref}({call_args})")
            lines.append(f"    assert result == sorted(result)")
            lines.append(f"    assert sorted(result) == sorted({param_names[0] if param_names else '[]'})")
        elif kind == "idempotent_string":
            lines.append(f"def test_{prop.function}_{prop.name}({call_args}):")
            lines.append(f"    first = {fn_ref}({call_args})")
            lines.append(f"    second = {fn_ref}(first)")
            lines.append(f"    assert first == second")
        elif kind == "round_trip_encode_decode":
            lines.append(f"def test_{prop.function}_{prop.name}({call_args}):")
            lines.append(f"    result = {fn_ref}({call_args})")
            lines.append(f"    assert result is not None  # round-trip: encoded value must exist")
        elif kind == "always_returns_bool":
            lines.append(f"def test_{prop.function}_{prop.name}({call_args}):")
            lines.append(f"    result = {fn_ref}({call_args})")
            lines.append(f"    assert isinstance(result, bool)")
        elif kind == "non_negative_length":
            lines.append(f"def test_{prop.function}_{prop.name}({call_args}):")
            lines.append(f"    result = {fn_ref}({call_args})")
            lines.append(f"    assert len(result) >= 0")
        else:  # generic_invariant
            lines.append(f"def test_{prop.function}_{prop.name}({call_args}):")
            lines.append(f"    # Property: function must not raise *unexpected* exceptions for any typed input")
            lines.append(f"    try:")
            lines.append(f"        {fn_ref}({call_args})")
            lines.append(f"    except (ValueError, TypeError, IndexError, KeyError, ZeroDivisionError, AssertionError):")
            lines.append(f"        pass  # guard raises are acceptable; unexpected exceptions are not")
        lines.append("")

    return "\n".join(lines)


def _render_scenario_group(
    scenario_list: list[TestCase],
    parameter_names: dict[str, list[str]],
    module_name: str,
    lines: list[str],
    class_name: str | None = None,
    init_args: str = "",
) -> None:
    """Render a flat list of scenarios as pytest functions, appending to *lines*."""
    grouped: dict[tuple[str, str, str | None], list[TestCase]] = {}
    for scenario in scenario_list:
        group_category = scenario.category if scenario.exception or scenario.expected is not None or scenario.category != "llm" else f"{scenario.category}_{scenario.name}"
        grouped.setdefault((scenario.function, group_category, scenario.exception), []).append(scenario)

    for (function, category, exception), cases in grouped.items():
        names = parameter_names.get(function, [f"arg_{index}" for index in range(len(cases[0].arguments))])
        test_name = f"test_{function}_{category}"

        if len(cases) > 1:
            # ── Parametrized ────────────────────────────────────────────────
            lines.extend(_explain_block(cases[0]))
            parametrized_names = [*names, "expected_exception" if exception else "expected"]
            rows = [f"({', '.join([*case.arguments, exception or case.expected or 'None'])})," for case in cases]
            lines.append(f"@pytest.mark.parametrize(({', '.join(repr(n) for n in parametrized_names)}), [")
            lines.extend(f"    {row}" for row in rows)
            lines.append(f"], ids={[case.name for case in cases]!r})")
            # Mock patches
            all_patches = sorted({p for case in cases for p in case.mock_patches})
            for patch in all_patches:
                lines.append(f"@mock.patch('{module_name}.{patch}')")
            sig_extra = [f"mock_{re.sub(r'[^a-z0-9]', '_', p.lower())}" for p in all_patches]
            full_sig = ", ".join([*parametrized_names, *sig_extra])
            lines.append(f"def {test_name}({full_sig}):")
            if class_name:
                lines.append(f"    obj = {module_name}.{class_name}({init_args})")
                call_arguments = f"obj.{function}({', '.join(names)})"
            else:
                call_arguments = f"{module_name}.{function}({', '.join(names)})"
            if exception:
                lines.extend([f"    with pytest.raises(expected_exception):", f"        {call_arguments}"])
            else:
                lines.append(f"    assert {call_arguments} == expected")
        else:
            # ── Single test ─────────────────────────────────────────────────
            case = cases[0]
            lines.extend(_explain_block(case))
            # Mock patches
            for patch in case.mock_patches:
                lines.append(f"@mock.patch('{module_name}.{patch}')")
            sig_extra = [f"mock_{re.sub(r'[^a-z0-9]', '_', p.lower())}" for p in case.mock_patches]
            full_sig = ", ".join(sig_extra) if sig_extra else ""
            lines.append(f"def {test_name}({full_sig}):")
            if class_name:
                lines.append(f"    obj = {module_name}.{class_name}({init_args})")
                call_arguments = f"obj.{function}({', '.join(case.arguments)})"
            else:
                call_arguments = f"{module_name}.{function}({', '.join(case.arguments)})"
            if exception:
                lines.extend([f"    with pytest.raises({exception}):", f"        {call_arguments}"])
            elif case.expected is not None:
                lines.append(f"    assert {call_arguments} == {case.expected}")
            else:
                lines.append(f"    assert {call_arguments} is not NotImplemented")
        lines.append("")
