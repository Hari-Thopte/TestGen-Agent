from types import SimpleNamespace
from unittest.mock import patch
import runner
from dashboard import _coverage_text, _passed_count


def test_missing_coverage_is_not_zero():
    assert _coverage_text(None) == "Unavailable"
    assert _coverage_text(0.0) == "0.0%"


def test_pytest_summary_counts_cases_not_words():
    assert _passed_count("23 passed, 1 skipped in 0.12s") == 23
    assert _passed_count("collection failed") is None


def test_coverage_selects_requested_module(tmp_path):
    import json
    module = tmp_path / "z_target.py"
    module.write_text("def answer(): return 42\n")
    def execute(command, workspace, sandbox_mode, timeout):
        if "json" in command:
            (workspace / "coverage.json").write_text(json.dumps({"files": {
                "a_dependency.py": {"summary": {"percent_covered": 100}},
                "z_target.py": {"summary": {"percent_covered": 50}, "missing_lines": [2], "missing_branches": []}
            }}))
        return SimpleNamespace(returncode=0, stdout="2 passed", stderr="")
    with patch.object(runner, "_execute", side_effect=execute):
        result = runner.run_tests(module, "", sandbox_mode="local")
    assert result.coverage_percent == 50
    assert result.uncovered_lines == [2]
