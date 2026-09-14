"""The bounded test-engineering agent loop."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from analyzer import ClassInfo, FunctionInfo, analyze_module_full
from llm import ScenarioPlanner
from quality import QualityScore, compute_quality_score
from repair import RepairAction, repair_generated_cases
from runner import RunResult, run_tests
from test_generator import (
    PropertyScenario,
    Scenario,
    baseline_properties,
    baseline_scenarios,
    generate_coverage_cases,
    render_tests,
    _detect_hypothesis_strategies,
    _infer_property_kind,
)


@dataclass(frozen=True)
class AgentResult:
    source: str
    functions: list[FunctionInfo]
    scenarios: list[Scenario]
    properties: list[PropertyScenario]
    test_code: str
    runs: list[RunResult]
    behavior_spec: str
    provider: str
    repairs: list[RepairAction]
    quality: QualityScore
    classes: list[ClassInfo]
    # Per-iteration coverage history (one entry per run, for charting)
    coverage_history: list[float]


def _module_import_path(module_path: Path, source_root: Path) -> str:
    relative = module_path.relative_to(source_root).with_suffix("")
    parts = relative.parts[:-1] if relative.name == "__init__" else relative.parts
    if not parts:
        raise ValueError("The selected module must not be the project root __init__.py.")
    return ".".join(parts)


def _prioritize_uncovered(functions: list[FunctionInfo], uncovered_lines: list[int]) -> list[tuple[FunctionInfo, list[int]]]:
    """Return (function, [their uncovered lines]) sorted by most uncovered lines first."""
    ranked: list[tuple[FunctionInfo, list[int]]] = []
    for function in functions:
        targeted = [l for l in uncovered_lines if function.start_line <= l <= function.end_line]
        if targeted:
            ranked.append((function, targeted))
    return sorted(ranked, key=lambda x: len(x[1]), reverse=True)


def _generate_targeted_hypothesis(function: FunctionInfo) -> PropertyScenario | None:
    """Produce a generic_invariant property test for complex branching functions."""
    if len(function.branches) < 3 or not function.required_parameters:
        return None
    kind = _infer_property_kind(function) or "generic_invariant"
    strategies = _detect_hypothesis_strategies(function)
    return PropertyScenario(
        function=function.name,
        name=f"property_targeted_{kind}",
        property_kind=kind,
        reason=f"Function has {len(function.branches)} branches; property-based testing exercises random inputs to hit all paths.",
        strategies=strategies,
        class_name=function.class_name,
    )


def run_agent(
    module_path: str | Path,
    iterations: int = 2,
    sandbox_mode: str = "docker",
    keep_workspace: bool = False,
    source_root: str | Path | None = None,
    target_coverage: float = 90.0,
    enable_properties: bool = True,
    enable_coverage_loop: bool = True,
    progress_callback: Callable[[str, str, float], None] | None = None,
) -> AgentResult:
    def report(stage: str, detail: str, progress: float) -> None:
        if progress_callback:
            progress_callback(stage, detail, progress)

    if not 0 < target_coverage <= 100:
        raise ValueError("target_coverage must be greater than zero and at most 100")
    resolved_module = Path(module_path).resolve()
    project_root = Path(source_root).resolve() if source_root else resolved_module.parent
    module_name = _module_import_path(resolved_module, project_root)

    report("Analyze", "Reading syntax, functions, classes, and branch paths", 0.08)
    source, functions, classes = analyze_module_full(resolved_module)

    planner = ScenarioPlanner()
    scenarios = baseline_scenarios(functions)
    properties = baseline_properties(functions) if enable_properties else []
    behavior_spec = "Rule-based baseline scenarios."
    provider = "deterministic baseline"
    runs: list[RunResult] = []
    repairs: list[RepairAction] = []
    coverage_history: list[float] = []
    maximum_iterations = max(1, min(iterations if enable_coverage_loop else 1, 3))
    report("Plan", f"Preparing scenarios for {len(functions)} callable target(s)", 0.20)

    prev_coverage: float | None = None

    for iteration in range(maximum_iterations):
        iteration_progress = iteration / maximum_iterations
        report("Generate", f"Building test candidates · pass {iteration + 1} of {maximum_iterations}", 0.28 + iteration_progress * 0.38)
        if planner.enabled:
            previous_tests = render_tests(module_name, scenarios, properties, functions, classes)
            plan = planner.plan(source, functions, runs[-1].uncovered_lines if runs else None, previous_tests, classes=classes)
            behavior_spec, provider = plan.behavior_spec, plan.provider
            existing_names = {(item.function, item.name) for item in scenarios}
            scenarios.extend(item for item in plan.scenarios if (item.function, item.name) not in existing_names)
            if enable_properties:
                properties.extend(item for item in plan.properties if (item.function, item.name) not in {(p.function, p.name) for p in properties})

        test_code = render_tests(module_name, scenarios, properties, functions, classes)
        report("Validate", f"Running pytest and measuring coverage · pass {iteration + 1}", 0.40 + iteration_progress * 0.38)
        result = run_tests(resolved_module, test_code, sandbox_mode=sandbox_mode, keep_workspace=keep_workspace, source_root=project_root)
        runs.append(result)
        coverage_history.append(result.coverage_percent or 0.0)

        if not result.passed:
            report("Repair", "Reviewing failures and repairing generated cases", 0.55 + iteration_progress * 0.30)
            repaired_cases, repair_actions = repair_generated_cases(scenarios, result.pytest_output)
            if not repair_actions:
                break
            scenarios = repaired_cases
            repairs.extend(repair_actions)
            test_code = render_tests(module_name, scenarios, properties, functions, classes)
            repaired_result = run_tests(resolved_module, test_code, sandbox_mode=sandbox_mode, keep_workspace=keep_workspace, source_root=project_root)
            runs.append(repaired_result)
            coverage_history.append(repaired_result.coverage_percent or 0.0)
            if not repaired_result.passed:
                break
            result = repaired_result

        current_coverage = result.coverage_percent or 0.0
        needs_improvement = bool(
            result.uncovered_lines
            or result.uncovered_branches
            or (result.coverage_percent is not None and result.coverage_percent < target_coverage)
        )
        if not needs_improvement or not enable_coverage_loop:
            break

        # ── Smart loop: detect if coverage is stuck and switch strategy ────────
        coverage_stalled = prev_coverage is not None and current_coverage <= prev_coverage + 0.5
        prev_coverage = current_coverage

        if coverage_stalled and enable_properties:
            report("Improve", "Coverage stalled; exploring uncovered paths with properties", 0.66 + iteration_progress * 0.22)
            # Coverage isn't improving with deterministic cases → add Hypothesis tests for complex functions
            ranked = _prioritize_uncovered(functions, result.uncovered_lines + [b[0] for b in result.uncovered_branches])
            added_hypothesis = False
            for function, _ in ranked[:3]:
                prop = _generate_targeted_hypothesis(function)
                if prop and (prop.function, prop.name) not in {(p.function, p.name) for p in properties}:
                    properties.append(prop)
                    added_hypothesis = True
            if not added_hypothesis:
                # Nothing new to add — stop to avoid infinite loop
                break
        elif not planner.enabled:
            report("Improve", "Targeting the remaining uncovered lines and branches", 0.66 + iteration_progress * 0.22)
            # Deterministic fallback: generate targeted boundary/negative cases
            existing_cases = {(case.function, tuple(case.arguments), case.expected, case.exception) for case in scenarios}
            follow_up_cases = generate_coverage_cases(
                functions, result.uncovered_lines + [branch[0] for branch in result.uncovered_branches]
            )
            new_cases = [case for case in follow_up_cases if (case.function, tuple(case.arguments), case.expected, case.exception) not in existing_cases]
            if not new_cases:
                break
            scenarios.extend(new_cases)

    # ── Final quality score ────────────────────────────────────────────────────
    # Build a temporary result-like object for quality computation
    class _TmpResult:
        def __init__(self) -> None:
            self.runs = runs
            self.scenarios = scenarios
            self.properties = properties
            self.repairs = repairs

    report("Score", "Calculating suite quality and assembling the report", 0.94)
    quality = compute_quality_score(_TmpResult())
    report("Complete", "Test suite and evidence are ready", 1.0)

    return AgentResult(
        source, functions, scenarios, properties,
        test_code, runs, behavior_spec, provider, repairs,
        quality, classes, coverage_history,
    )
