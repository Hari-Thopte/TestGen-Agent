"""Coverage reporting that distinguishes missing measurements from zero coverage."""
from __future__ import annotations
import re
from collections import Counter
import streamlit as st


def _coverage_text(value: float | None) -> str:
    return "Unavailable" if value is None else f"{value:.1f}%"


def _passed_count(output: str) -> int | None:
    matches = re.findall(r"\b(\d+) passed\b", output)
    return int(matches[-1]) if matches else None


def render_before_after_comparison(result: object) -> None:
    runs = result.runs
    first, last = runs[0].coverage_percent, runs[-1].coverage_percent
    left, middle, right = st.columns(3)
    left.metric("First measured run", _coverage_text(first))
    middle.metric("Change", f"{last - first:+.1f} pts" if first is not None and last is not None else "Unavailable")
    right.metric("Latest run", _coverage_text(last))
    st.caption("Comparison is between generated-suite runs, not your project's pre-existing test coverage.")
    rows = []
    for index, run in enumerate(runs, 1):
        rows.append({"Run": index, "Tests passed": _passed_count(run.pytest_output), "Coverage": _coverage_text(run.coverage_percent), "Status": "Passed" if run.passed else "Failed"})
    st.dataframe(rows, width="stretch", hide_index=True)


def render_coverage_dashboard(result: object, target_coverage: float = 90.0) -> None:
    latest = result.runs[-1]
    coverage = latest.coverage_percent
    reached = latest.passed and coverage is not None and coverage >= target_coverage
    columns = st.columns(3)
    columns[0].metric("Coverage", _coverage_text(coverage))
    columns[1].metric("Target", f"{target_coverage:.0f}%")
    columns[2].metric("Status", "Target reached" if reached else "Needs review")
    if coverage is not None:
        st.progress(min(100, max(0, round(coverage))), text=f"Coverage target: {target_coverage:.0f}%")
        st.markdown(
            f'<div class="coverage-track" role="progressbar" aria-label="Coverage progress" aria-valuenow="{coverage:.1f}" aria-valuemin="0" aria-valuemax="100"><div class="coverage-fill" style="width:{min(100, max(0, coverage)):.1f}%"></div></div>',
            unsafe_allow_html=True,
        )
    else:
        st.info("No coverage measurement is available for this run. See the run logs.")
    st.subheader("Coverage across runs")
    render_before_after_comparison(result)
    timeline = []
    for index, run in enumerate(result.runs, 1):
        coverage_value = _coverage_text(run.coverage_percent)
        tone = "ok" if run.passed else "bad"
        timeline.append(f'<div class="run-timeline-item"><span class="timeline-dot {tone}"></span><div><b>Run {index}</b><span>{coverage_value}</span><small>{"Passed" if run.passed else "Needs attention"}</small></div></div>')
    st.markdown('<div class="run-timeline">' + "".join(timeline) + '</div>', unsafe_allow_html=True)
    categories = Counter(case.category for case in result.scenarios)
    if result.properties:
        categories["hypothesis"] += len(result.properties)
    if categories:
        st.subheader("Test mix")
        st.bar_chart(dict(categories), color="#087f70")
    with st.expander("Why these tests were generated"):
        st.dataframe([{"Function": case.function, "Type": case.category, "Why": case.reason} for case in result.scenarios], width="stretch", hide_index=True)
    if result.repairs:
        with st.expander("Auto-repair history — review required", expanded=True):
            st.dataframe([{"Test case": repair.case_name, "Action": repair.action, "Reason": repair.reason} for repair in result.repairs], width="stretch", hide_index=True)
