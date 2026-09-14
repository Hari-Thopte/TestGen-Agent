"""Execute generated tests in a Docker security sandbox by default."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


SANDBOX_IMAGE = "testgen-sandbox:latest"
DOCKER_UNAVAILABLE_ERROR = """Error: Docker is not running or not available.

TestGen Agent requires a Docker daemon to run tests securely in the
testgen-sandbox:latest container.

Options:
1. Start Docker Desktop and ensure the daemon is running.
2. Build the sandbox image if you haven't already:
   docker build -t testgen-sandbox:latest .
3. If you understand the risks and still want to run tests locally,
   use the --unsafe-local flag (not recommended for untrusted code)."""


@dataclass(frozen=True)
class RunResult:
    passed: bool
    pytest_output: str
    coverage_percent: float | None
    uncovered_lines: list[int]
    uncovered_branches: list[list[int]]
    workspace: Path


def _execute(command: list[str], workspace: Path, sandbox_mode: str, timeout: int) -> subprocess.CompletedProcess[str]:
    if sandbox_mode == "local":
        return subprocess.run(command, cwd=workspace, capture_output=True, text=True, timeout=timeout)
    docker_command = ["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--pids-limit", "64", "--memory", "256m", "--cpus", "1", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "10001:10001", "-v", f"{workspace}:/workspace:rw", "-w", "/workspace", SANDBOX_IMAGE, *command]
    try:
        completed = subprocess.run(docker_command, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as error:
        raise RuntimeError(DOCKER_UNAVAILABLE_ERROR) from error
    if completed.returncode != 0 and "failed to connect to the docker api" in completed.stderr.lower():
        raise RuntimeError(DOCKER_UNAVAILABLE_ERROR)
    return completed


def docker_available() -> bool:
    """Return whether the Docker daemon can serve secure TestGen runs."""
    try:
        completed = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def run_tests(module_path: str | Path, test_code: str, sandbox_mode: str = "docker", keep_workspace: bool = False, source_root: str | Path | None = None) -> RunResult:
    """Run copied code with no network, low privileges and resource limits in Docker."""
    if sandbox_mode not in {"docker", "local"}:
        raise ValueError("sandbox_mode must be 'docker' or 'local'")
    source_path = Path(module_path).resolve()
    project_root = Path(source_root).resolve() if source_root else source_path.parent
    if source_path != project_root and project_root not in source_path.parents:
        raise ValueError("module_path must be inside source_root")
    workspace = Path(tempfile.mkdtemp(prefix="testgen-"))
    shutil.copytree(project_root, workspace, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", ".venv", "venv", "__pycache__", ".pytest_cache"))
    module_relative = source_path.relative_to(project_root)
    test_path = workspace / module_relative.parent / f"test_{source_path.stem}.py"
    test_path.write_text(test_code, encoding="utf-8")
    test_relative = test_path.relative_to(workspace).as_posix()
    coverage_file = workspace / "coverage.json"
    command = ["python", "-m", "coverage", "run", "--branch", "-m", "pytest", "-q", test_relative] if sandbox_mode == "docker" else [sys.executable, "-m", "coverage", "run", "--branch", "-m", "pytest", "-q", test_relative]
    completed = _execute(command, workspace, sandbox_mode, 35)
    output = (completed.stdout + completed.stderr).strip()
    coverage_percent: float | None = None
    uncovered_lines: list[int] = []
    uncovered_branches: list[list[int]] = []
    if completed.returncode == 0:
        report_command = ["python", "-m", "coverage", "json", "-o", "coverage.json"] if sandbox_mode == "docker" else [sys.executable, "-m", "coverage", "json", "-o", "coverage.json"]
        report_run = _execute(report_command, workspace, sandbox_mode, 20)
        if report_run.returncode == 0 and coverage_file.exists():
            report = json.loads(coverage_file.read_text(encoding="utf-8"))
            # Select the requested module, not an imported dependency or generated test.
            target = module_relative.as_posix()
            file_data = next((data for name, data in report.get("files", {}).items()
                              if name.replace("\\", "/") == target), {})
            coverage_percent = file_data.get("summary", {}).get("percent_covered")
            uncovered_lines = file_data.get("missing_lines", [])
            uncovered_branches = file_data.get("missing_branches", [])
    result = RunResult(completed.returncode == 0, output, coverage_percent, uncovered_lines, uncovered_branches, workspace)
    if not keep_workspace:
        shutil.rmtree(workspace, ignore_errors=True)
    return result
