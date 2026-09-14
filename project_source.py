"""Safe, temporary project intake for uploads and public GitHub repositories."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import os
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse


MAX_PROJECT_FILES = 250
MAX_FILE_BYTES = 2_000_000
IGNORED_PARTS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache"}


def safe_relative_path(value: str) -> Path:
    """Validate an upload path before writing it below a temporary project root."""
    normalized = PurePosixPath(value.replace("\\", "/"))
    if normalized.is_absolute() or ".." in normalized.parts or not normalized.parts or normalized.name in {"", ".", ".."}:
        raise ValueError("Uploaded paths must be relative paths inside the project.")
    if any(part in IGNORED_PARTS for part in normalized.parts):
        raise ValueError(f"The path '{value}' is not allowed in an uploaded project.")
    return Path(*normalized.parts)


def python_modules(root: Path) -> list[str]:
    """Return selectable Python modules relative to *root*."""
    modules = []
    for path in root.rglob("*.py"):
        relative = path.relative_to(root)
        if not any(part in IGNORED_PARTS for part in relative.parts):
            modules.append(relative.as_posix())
    return sorted(modules)


def write_files(root: Path, files: dict[str, bytes]) -> None:
    if len(files) > MAX_PROJECT_FILES:
        raise ValueError(f"Projects are limited to {MAX_PROJECT_FILES} uploaded files.")
    for name, content in files.items():
        relative = safe_relative_path(name)
        if len(content) > MAX_FILE_BYTES:
            raise ValueError(f"'{name}' exceeds the {MAX_FILE_BYTES // 1_000_000} MB file limit.")
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)


def parse_github_url(url: str) -> str:
    """Accept only public HTTPS GitHub repository URLs and return a clone URL."""
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
        raise ValueError("Use a public HTTPS GitHub repository URL, for example https://github.com/owner/repository.")
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) != 2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts):
        raise ValueError("GitHub URLs must point to a repository root: https://github.com/owner/repository.")
    return f"https://github.com/{parts[0]}/{parts[1].removesuffix('.git')}.git"


def load_github_repository(url: str) -> dict[str, bytes]:
    """Clone a bounded public repository and return safe project files in memory."""
    clone_url = parse_github_url(url)
    temporary_root = Path(tempfile.mkdtemp(prefix="testgen-repo-"))
    repository_path = temporary_root / "repository"
    try:
        environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
        completed = subprocess.run(["git", "clone", "--depth", "1", "--no-tags", "--single-branch", clone_url, str(repository_path)], capture_output=True, text=True, timeout=60, env=environment)
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()
            raise RuntimeError(f"Could not clone the GitHub repository. {detail}")
        selected_files: dict[str, bytes] = {}
        for path in repository_path.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(repository_path)
            if any(part in IGNORED_PARTS for part in relative.parts) or path.stat().st_size > MAX_FILE_BYTES:
                continue
            if len(selected_files) >= MAX_PROJECT_FILES:
                break
            selected_files[relative.as_posix()] = path.read_bytes()
        if not python_modules_from_files(selected_files):
            raise ValueError("The repository does not contain a supported Python module.")
        return selected_files
    except FileNotFoundError as error:
        raise RuntimeError("Git is required for GitHub URL import. Install Git and try again.") from error
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)


def python_modules_from_files(files: dict[str, bytes]) -> list[str]:
    return sorted(name for name in files if name.endswith(".py") and not any(part in IGNORED_PARTS for part in PurePosixPath(name).parts))
