"""Test Quality Score — deterministic, no LLM required."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class QualityScore:
    coverage_score: float        # 0-100 weighted by coverage %
    diversity_score: float       # 0-100 mix of test categories
    explainability_score: float  # 0-100 proportion of tests with reasons
    hypothesis_score: float      # 0-100 bonus for property tests
    repair_penalty: float        # 0-100 deduction for many auto-repairs
    overall: float               # 0-100 weighted final
    grade: str                   # A / B / C / D / F
    verdict: str                 # short human-readable summary


def _grade(score: float) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    if score >= 45:
        return "D"
    return "F"


def _verdict(score: float, coverage: float, has_hypothesis: bool, repairs: int) -> str:
    parts: list[str] = []
    if coverage >= 90:
        parts.append("Excellent coverage.")
    elif coverage >= 75:
        parts.append("Good coverage.")
    elif coverage >= 50:
        parts.append("Moderate coverage — consider adding more cases.")
    else:
        parts.append("Low coverage — many paths untested.")
    if has_hypothesis:
        parts.append("Property-based tests add confidence.")
    if repairs > 0:
        parts.append(f"{repairs} test(s) needed auto-repair.")
    return " ".join(parts) or "Tests generated successfully."


def compute_quality_score(result: object) -> QualityScore:
    """Compute quality score from an AgentResult without requiring any import of AgentResult."""
    runs = getattr(result, "runs", [])
    scenarios = getattr(result, "scenarios", [])
    properties = getattr(result, "properties", [])
    repairs = getattr(result, "repairs", [])

    # ── Coverage score (0-100) ──────────────────────────────────────────────
    latest_coverage = (runs[-1].coverage_percent or 0.0) if runs else 0.0
    coverage_score = min(100.0, latest_coverage)

    # ── Diversity score (0-100) ─────────────────────────────────────────────
    categories = {s.category for s in scenarios}
    all_categories = {"happy", "boundary", "negative", "llm", "hypothesis"}
    # bonus for hypothesis property tests
    if properties:
        categories.add("hypothesis")
    diversity_score = min(100.0, (len(categories & all_categories) / max(len(all_categories), 1)) * 100)

    # ── Explainability score (0-100) ────────────────────────────────────────
    total = len(scenarios) + len(properties)
    with_reason = sum(1 for s in scenarios if s.reason and s.reason.strip()) + sum(
        1 for p in properties if p.reason and p.reason.strip()
    )
    explainability_score = (with_reason / total * 100) if total else 0.0

    # ── Hypothesis score (0-100) ────────────────────────────────────────────
    hypothesis_score = min(100.0, len(properties) * 25.0)  # each property test worth 25 pts, cap 100

    # ── Repair penalty (deducted from 100) ─────────────────────────────────
    repair_count = len(repairs)
    penalty_raw = min(40.0, repair_count * 10.0)      # up to 40 pts penalty
    repair_score = 100.0 - penalty_raw               # higher = fewer repairs

    # ── Overall (weighted) ──────────────────────────────────────────────────
    overall = (
        coverage_score * 0.35
        + diversity_score * 0.20
        + explainability_score * 0.15
        + hypothesis_score * 0.15
        + repair_score * 0.15
    )

    return QualityScore(
        coverage_score=round(coverage_score, 1),
        diversity_score=round(diversity_score, 1),
        explainability_score=round(explainability_score, 1),
        hypothesis_score=round(hypothesis_score, 1),
        repair_penalty=round(penalty_raw, 1),
        overall=round(overall, 1),
        grade=_grade(overall),
        verdict=_verdict(overall, latest_coverage, bool(properties), repair_count),
    )
