"""OpenAI-compatible structured scenario planning with a deterministic fallback."""

from __future__ import annotations

import json
import os
import ssl
import time
from dataclasses import dataclass
from typing import Any
from urllib import error, request

from analyzer import ClassInfo, FunctionInfo
from test_generator import PROPERTY_KINDS, PropertyScenario, Scenario, sanitize_properties, sanitize_scenarios


MISSING_API_KEY_WARNING = """Warning: OPENAI_API_KEY is not set.

Running in baseline mode:
- LLM-based behavior inference: disabled
- LLM-based test scenario generation: disabled
- Using deterministic, rule-based tests only.

To enable full agent capabilities, set the environment variable:
  export OPENAI_API_KEY=\"sk-...\""""

# Default model — gpt-4o-mini is fast, cheap, and supports JSON mode.
# Override with env var TESTGEN_MODEL if you want gpt-4o, gpt-4-turbo, etc.
_DEFAULT_MODEL = "gpt-4o-mini"


@dataclass(frozen=True)
class PlanResult:
    scenarios: list[Scenario]
    properties: list[PropertyScenario]
    behavior_spec: str
    provider: str


def _ssl_context() -> ssl.SSLContext:
    """Return a verified SSL context compatible with OpenAI on Windows."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def _post_json(url: str, payload: bytes, headers: dict[str, str], timeout: int = 60, retries: int = 3) -> dict[str, Any]:
    """POST JSON to *url* with retry on connection-reset errors."""
    ctx = _ssl_context()
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            req = request.Request(url, data=payload, headers=headers, method="POST")
            with request.urlopen(req, timeout=timeout, context=ctx) as response:
                return json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            # HTTP errors (4xx/5xx) — don't retry, surface immediately
            details = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"OpenAI API HTTP {exc.code}: {details}") from exc
        except (OSError, ConnectionResetError, TimeoutError) as exc:
            last_error = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))   # 1.5s, 3s back-off
            continue
    raise RuntimeError(f"OpenAI API request failed after {retries} attempts: {last_error}")


class ScenarioPlanner:
    def __init__(self) -> None:
        self.api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.model = os.getenv("TESTGEN_MODEL", _DEFAULT_MODEL)
        self.base_url = os.getenv("TESTGEN_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def plan(
        self,
        source: str,
        functions: list[FunctionInfo],
        uncovered_lines: list[int] | None = None,
        existing_tests: str = "",
        classes: list[ClassInfo] | None = None,
    ) -> PlanResult:
        if not self.enabled:
            return PlanResult([], [], "LLM disabled: set OPENAI_API_KEY to enable behavioral inference.", "deterministic fallback")

        # Rich function metadata including class context and mock deps
        metadata = [
            {
                "name": fn.name,
                "class": fn.class_name,
                "parameters": fn.parameters,
                "required_parameters": fn.required_parameters,
                "annotations": fn.annotations,
                "return_annotation": fn.return_annotation,
                "docstring": fn.docstring,
                "branches": fn.branches,
                "raises": fn.raise_lines,
                "mock_deps": fn.mock_deps,
            }
            for fn in functions
        ]

        # Class metadata so the LLM knows how to instantiate them
        class_metadata = [
            {
                "name": cls.name,
                "docstring": cls.docstring,
                "init_params": cls.init_params,
                "init_annotations": cls.init_annotations,
                "methods": [m.name for m in cls.methods],
            }
            for cls in (classes or [])
        ]

        allowed_kinds = sorted(PROPERTY_KINDS)

        prompt = {
            "task": (
                "You are a careful Python test engineer. Infer the behavior of each function/method "
                "and return a rich set of test scenarios. Include happy-path, boundary, negative, and "
                "property-based tests. For class methods, use the class_name field."
            ),
            "source": source,
            "functions": metadata,
            "classes": class_metadata,
            "uncovered_lines": uncovered_lines or [],
            "existing_tests": existing_tests[:3000] if existing_tests else "",   # trim to save tokens
            "rules": [
                "Return valid JSON only — no markdown, no code fences.",
                "All 'arguments' and 'expected' values must be valid Python literals (strings, ints, floats, lists, dicts, bools, None). Never use function calls or imports.",
                "Allowed exception names: AssertionError, IndexError, KeyError, TypeError, ValueError, ZeroDivisionError.",
                f"Allowed property_kind values: {', '.join(allowed_kinds)}.",
                "For class methods, set 'class_name' to the class name in each scenario.",
                "Each scenario 'name' must be unique snake_case, max 80 chars.",
                "Do not set both 'expected' and 'exception' on the same scenario.",
                "Provide a short 'reason' string (max 120 chars) explaining why each test was generated.",
            ],
            "schema": {
                "behavior_spec": "short description of overall module behavior",
                "scenarios": [
                    {
                        "function": "function or method name (must exist in functions list)",
                        "class_name": "ClassName or null for module-level functions",
                        "name": "unique_snake_case_test_name",
                        "arguments": ["Python literal", "..."],
                        "expected": "Python literal or null",
                        "exception": "ExceptionName or null",
                        "reason": "short explanation",
                    }
                ],
                "properties": [
                    {
                        "function": "function name",
                        "class_name": "ClassName or null",
                        "name": "unique_snake_case",
                        "property_kind": f"one of: {', '.join(allowed_kinds)}",
                        "reason": "short explanation",
                    }
                ],
            },
        }

        payload = json.dumps(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": "You are a careful Python test engineer. Always respond with valid JSON only."},
                    {"role": "user", "content": json.dumps(prompt)},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
                "max_tokens": 4096,
            }
        ).encode("utf-8")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        try:
            body = _post_json(f"{self.base_url}/chat/completions", payload, headers)
            raw = json.loads(body["choices"][0]["message"]["content"])
        except (RuntimeError, KeyError, IndexError, ValueError, json.JSONDecodeError) as exc:
            return PlanResult([], [], f"LLM request failed: {exc}", "deterministic fallback")

        known_functions = {fn.name for fn in functions}
        return PlanResult(
            sanitize_scenarios(raw.get("scenarios"), known_functions),
            sanitize_properties(raw.get("properties"), known_functions),
            str(raw.get("behavior_spec", "")),
            f"OpenAI ({self.model})",
        )
