"""Command-line entry point for the TestGen Agent."""

from __future__ import annotations

import argparse
from pathlib import Path

from agent import run_agent
from llm import MISSING_API_KEY_WARNING


def _coverage_bar(percent: float, width: int = 24) -> str:
    filled = round(width * percent / 100)
    return f"[{'#' * filled}{'-' * (width - filled)}]"


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate, validate, and improve pytest tests for a Python module.")
    parser.add_argument("module", type=Path, help="Python module containing public top-level functions.")
    parser.add_argument("--iterations", type=int, default=2, help="Maximum coverage iterations (1-3).")
    parser.add_argument("--target-coverage", type=float, default=90.0, help="Coverage target percentage used by the improvement loop (default: 90).")
    parser.add_argument("--write-tests", type=Path, help="Save the generated test module at this path.")
    parser.add_argument("--keep-workspace", action="store_true", help="Keep the temporary execution directory.")
    parser.add_argument("--unsafe-local", action="store_true", help="Run outside Docker. Use only for trusted development code.")
    parser.add_argument("--project-root", type=Path, help="Project root used to preserve package and sibling imports.")
    arguments = parser.parse_args()
    try:
        result = run_agent(arguments.module, arguments.iterations, "local" if arguments.unsafe_local else "docker", arguments.keep_workspace, arguments.project_root, arguments.target_coverage)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    if arguments.write_tests:
        output_path = arguments.write_tests if arguments.write_tests.is_absolute() else arguments.module.resolve().parent / arguments.write_tests
        output_path.write_text(result.test_code, encoding="utf-8")
        print(f"Generated test file: {output_path}")
    if result.provider == "deterministic baseline":
        print(MISSING_API_KEY_WARNING + "\n")
    print(f"Detected {len(result.functions)} public function(s): {', '.join(item.name for item in result.functions) or 'none'}")
    print(f"Planner: {result.provider}\nBehavior spec: {result.behavior_spec}\n")
    print("Generated tests:\n")
    print(result.test_code)
    if result.repairs:
        print("\nAuto-repair actions:")
        for repair in result.repairs:
            print(f"- {repair.case_name}: {repair.action} ({repair.reason})")
    for index, run in enumerate(result.runs, start=1):
        print(f"\nIteration {index} result:\n{run.pytest_output}")
        if run.coverage_percent is not None:
            status = "target reached" if run.coverage_percent >= arguments.target_coverage else "improvement needed"
            print(f"Coverage: {_coverage_bar(run.coverage_percent)} {run.coverage_percent:.1f}% ({status}; target {arguments.target_coverage:.1f}%)")
            print(f"Uncovered lines: {run.uncovered_lines or 'none'}")
            if run.uncovered_branches:
                print(f"Uncovered branches: {run.uncovered_branches}")
        if arguments.keep_workspace:
            print(f"Workspace retained at: {run.workspace}")
    return 0 if result.runs[-1].passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
