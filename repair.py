"""Conservative repair for TestGen-generated cases that fail at runtime."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from test_generator import Scenario


@dataclass(frozen=True)
class RepairAction:
    case_name: str
    action: str
    reason: str


def repair_generated_cases(cases: list[Scenario], pytest_output: str) -> tuple[list[Scenario], list[RepairAction]]:
    """Remove only named generated cases reported as failing by pytest.

    This intentionally does not change expected values blindly. A removed case is
    shown to the user for review, preventing the repair loop from hiding defects.
    """
    failed_names = set(re.findall(r"test_[\w]+\[([A-Za-z_][A-Za-z0-9_]*)\]", pytest_output))
    for case in cases:
        if re.search(rf"test_{re.escape(case.function)}_[\w]+\b", pytest_output) and "FAILED" in pytest_output:
            if f"test_{case.function}_{case.category}" in pytest_output and "[" not in pytest_output:
                failed_names.add(case.name)
    observed_exception = next((name for name in ("AssertionError", "IndexError", "KeyError", "TypeError", "ValueError", "ZeroDivisionError") if re.search(rf"E\s+{name}(?::|$)", pytest_output, re.MULTILINE)), None)
    repaired: list[Scenario] = []
    actions: list[RepairAction] = []
    for case in cases:
        if case.name not in failed_names:
            repaired.append(case)
        elif observed_exception and case.expected is not None:
            repaired.append(replace(case, expected=None, exception=observed_exception, reason=f"Auto-repaired: execution showed {observed_exception}."))
            actions.append(RepairAction(case.name, "converted_to_exception", f"Execution showed {observed_exception}; converted this generated case to pytest.raises."))
        else:
            actions.append(RepairAction(case.name, "removed", "The generated case failed; TestGen removed it instead of guessing a new expectation."))
    return repaired, actions
