"""Premium Streamlit demo UI for the TestGen Agent."""

from __future__ import annotations

import os
import ast
import json
from datetime import datetime
import hashlib
import inspect
import subprocess
import difflib
from html import escape
import re
import tempfile
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv
load_dotenv()
from agent import run_agent
from dashboard import render_coverage_dashboard
from github_pr import create_generated_tests_pr
from project_source import load_github_repository, python_modules_from_files, write_files
from runner import docker_available


# ── Styles ─────────────────────────────────────────────────────────────────────

def _inject_styles() -> None:
    css = Path(__file__).with_name("ui.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _project_from_uploads(files: list[object]) -> dict[str, bytes]:
    return {file.name: file.getvalue() for file in files}


def _load_sample(sample_name: str) -> dict[str, bytes]:
    sample_path = Path(__file__).parent / "samples" / sample_name
    return {sample_path.name: sample_path.read_bytes()}


def _coverage_color(percent: float) -> str:
    if percent < 60:
        return "#ef4444"
    if percent < 80:
        return "#f59e0b"
    return "#22c55e"


def _score_bar(label: str, value: float, color: str = "#4f46e5") -> str:
    filled = min(100, value)
    return (
        f'<div style="margin-bottom:.6rem">'
        f'<div style="display:flex;justify-content:space-between;font-size:.8rem;color:#374151;">'
        f'<span>{label}</span><span style="font-weight:700;color:#111827">{value:.0f}</span></div>'
        f'<div class="score-bar-track"><div class="score-bar-fill" style="width:{filled}%;background:{color}"></div></div>'
        f'</div>'
    )


def _render_quality_card(quality: object) -> None:
    grade = quality.grade
    overall = quality.overall
    verdict = quality.verdict
    grade_class = f"grade-{grade}"
    overall_color = "#15803d" if grade == "A" else "#6d28d9" if grade == "B" else "#b45309" if grade == "C" else "#b91c1c"

    st.markdown(
        f"""
        <div class="quality-card">
          <div style="display:flex;align-items:center;margin-bottom:1rem">
            <div class="grade-badge {grade_class}">{grade}</div>
            <div>
              <div style="font-weight:800;font-size:1.1rem;color:#111827">Test Quality Score: {overall:.0f}/100</div>
              <div style="color:#4b5563;font-size:.85rem;margin-top:.15rem">{escape(verdict)}</div>
            </div>
          </div>
          {_score_bar("Coverage", quality.coverage_score, "#16a34a")}
          {_score_bar("Diversity", quality.diversity_score, "#7c3aed")}
          {_score_bar("Explainability", quality.explainability_score, "#0284c7")}
          {_score_bar("Hypothesis", quality.hypothesis_score, "#9333ea")}
          {_score_bar("Repair health (100 = no repairs needed)", 100 - quality.repair_penalty, overall_color)}
        </div>
        """,
        unsafe_allow_html=True,
    )


def _extract_individual_tests(test_code: str) -> list[tuple[str, str]]:
    """Keep decorators with each test; snippets are for inspection, not standalone execution."""
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return []
    lines = test_code.splitlines()
    chunks = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and (
            node.name.startswith("test_") or node.name.startswith("Test")
        ):
            start = min([node.lineno] + [item.lineno for item in node.decorator_list])
            chunks.append((node.name, "\n".join(lines[start - 1:node.end_lineno])))
    return chunks


def _history_path() -> Path:
    configured = os.getenv("TESTGEN_HISTORY_FILE", "").strip()
    return Path(configured).expanduser() if configured else Path(__file__).parent / ".testgen" / "history.json"


def _load_saved_history() -> list[dict[str, object]]:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return []
    try:
        payload = json.loads(_history_path().read_text(encoding="utf-8"))
        return payload if isinstance(payload, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_history(history: list[dict[str, object]]) -> None:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    serializable = []
    for item in history[:20]:
        result = item.get("result")
        serializable.append({
            "time": item.get("time", ""), "module": item.get("module", ""),
            "target": item.get("target", 90.0),
            "coverage": (result.runs[-1].coverage_percent if result else item.get("coverage")),
            "passed": (result.runs[-1].passed if result else item.get("passed", False)),
            "quality": (result.quality.overall if result else item.get("quality", 0)),
            "test_code": (result.test_code if result else item.get("test_code", "")),
            "source": item.get("source", ""),
        })
    try:
        path = _history_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(serializable, indent=2), encoding="utf-8")
    except OSError:
        pass


def _history_value(item: dict[str, object], key: str) -> object:
    result = item.get("result")
    if result:
        latest = result.runs[-1]
        return {"coverage": latest.coverage_percent, "passed": latest.passed,
                "quality": result.quality.overall, "test_code": result.test_code}.get(key)
    return item.get(key)


def _render_history_table(rows: list[dict[str, str]]) -> None:
    """Render history as theme-tokenized HTML so every theme colors the grid consistently."""
    headers = ("Time", "Module", "Target", "Coverage", "Status", "Quality")
    head = "".join(f"<th>{escape(header)}</th>" for header in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(row.get(header, '')))}</td>" for header in headers) + "</tr>"
        for row in rows
    )
    st.markdown(
        f'<div class="history-table-wrap"><table class="history-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>',
        unsafe_allow_html=True,
    )


def _sync_workspace_view() -> None:
    """Keep the selected primary tab in the URL so theme changes preserve it."""
    selected = st.session_state.get("primary_workspace_tabs", "Test workspace")
    view = {"Test workspace": "workspace", "Run history": "history", "Setup & guide": "setup"}.get(selected)
    if view:
        st.query_params["view"] = view
        if view == "workspace":
            st.query_params["focus"] = "workspace"


def _handle_scroll_request() -> None:
    """Handle the one-shot scroll requested by a tab change or completed run."""
    focus = str(st.query_params.get("focus", ""))
    if focus not in {"report", "workspace"}:
        return
    components.html(
        """<script>
        (() => {
          const parent = window.parent;
          const focus = "__FOCUS__";
          const move = () => {
            if (focus === 'workspace') parent.scrollTo({top: 0, behavior: 'smooth'});
            const anchor = parent.document.getElementById('testgen-report-anchor');
            if (focus === 'report' && anchor) {
              anchor.scrollIntoView({behavior: 'smooth', block: 'start'});
            }
            const url = new URL(parent.location.href);
            url.searchParams.delete('focus');
            parent.history.replaceState({}, '', url);
          };
          requestAnimationFrame(() => setTimeout(move, 80));
        })();
        </script>""".replace("__FOCUS__", focus),
        height=0,
      )


# ── Results renderer ────────────────────────────────────────────────────────────

def _render_results(result: object, repository_url: str | None, selected_module: str, target_coverage: float = 90.0, source_text: str = "") -> None:
    latest_run = result.runs[-1]
    coverage = latest_run.coverage_percent or 0.0
    color = _coverage_color(coverage)
    coverage_label = f"{coverage:.1f}%" if latest_run.coverage_percent is not None else "Unavailable"
    status = "PASSED" if latest_run.passed else "FAILED"
    repair_label = "REPAIRED" if result.repairs else "NO REPAIRS"
    st.markdown(
        f'<div class="run-badges"><span class="run-badge run-badge-{status.lower()}">● {status}</span>'
        f'<span class="run-badge">◌ {coverage_label} COVERAGE</span>'
        f'<span class="run-badge">⌁ {repair_label}</span><span class="run-badge">▣ {result.provider}</span></div>',
        unsafe_allow_html=True,
    )

    st.subheader("Your test report")
    st.caption(f"{selected_module} · {result.provider} · target {target_coverage:.0f}%")
    if not latest_run.passed:
        st.error("The generated suite has failures. Review the logs and assertions before using these tests.")
    if result.repairs:
        st.warning("Auto-repair changed or removed generated cases. Review the repair history before accepting the suite.")

    metrics = st.columns(4)
    metrics[0].metric("Coverage", coverage_label)
    metrics[1].metric("Test status", "Passed" if latest_run.passed else "Failed")
    metrics[2].metric("Generated cases", len(result.scenarios) + len(result.properties))
    metrics[3].metric("Quality score", f"{result.quality.overall:.0f}/100", help="A heuristic score. Review the assertions and repair history before accepting the suite.")

    # Classes detected
    classes = getattr(result, "classes", [])
    if classes:
        st.info(f"🏛️ Detected {len(classes)} class(es): {', '.join(c.name for c in classes)} — method tests generated inside `Test{classes[0].name}` class.")

    # Functions with mocks
    funcs_with_mocks = [f for f in result.functions if f.mock_deps]
    if funcs_with_mocks:
        mocks_summary = ", ".join(f"{f.name} → {', '.join(f.mock_deps)}" for f in funcs_with_mocks)
        st.warning(f"🎭 Mock detection: {mocks_summary}")

    # ── Tabs ──────────────────────────────────────────────────────────────────
    tests_tab, coverage_tab, missing_tab, explain_tab, quality_tab, logs_tab = st.tabs([
        "Generated tests", "Coverage", "Coverage gaps",
        "Explanations", "Quality", "Run logs",
    ])

    # ── Generated Tests tab ────────────────────────────────────────────────────
    with tests_tab:
        st.markdown("##### Source ↔ generated suite")
        source_view, suite_view = st.columns(2)
        with source_view:
            st.caption(f"SOURCE · {selected_module}")
            st.code(source_text or result.source, language="python", height=360)
        with suite_view:
            st.caption(f"GENERATED · test_{Path(selected_module).stem}.py")
            st.code(result.test_code, language="python", height=360)
        st.markdown("---")
        st.markdown("##### All Tests")
        st.code(result.test_code, language="python")
        dl_col, _ = st.columns([1, 2])
        with dl_col:
            st.download_button(
                "📥 Download all tests",
                result.test_code,
                file_name=f"test_{Path(selected_module).stem}.py",
                mime="text/x-python",
                width="stretch",
            )

        st.markdown("---")
        st.markdown("##### Explore individual tests")
        st.caption("Use the copy control on a code block. Download the full suite above to retain imports and fixtures.")
        chunks = _extract_individual_tests(result.test_code)
        search = st.text_input("Find a test", placeholder="Filter by function or test name")
        matches = [(name, code) for name, code in chunks if search.lower() in name.lower()]
        if not matches:
            st.info("No tests match your search.")
        for test_name, snippet in matches:
            with st.expander(test_name):
                st.code(snippet, language="python")

    # ── Coverage tab ────────────────────────────────────────────────────────────
    with coverage_tab:
        render_coverage_dashboard(result, target_coverage)

    # ── Missing lines tab ───────────────────────────────────────────────────────
    with missing_tab:
        if latest_run.coverage_percent is None:
            st.info("Coverage was not measured. Check the run logs; absence of gap data does not mean full coverage.")
        elif latest_run.uncovered_lines or latest_run.uncovered_branches:
            st.warning("The agent found remaining coverage gaps. Review these paths before merging.")
            col_l, col_r = st.columns(2)
            with col_l:
                st.markdown("**Uncovered lines**")
                st.write(latest_run.uncovered_lines or "none")
            with col_r:
                st.markdown("**Uncovered branches**")
                st.write(latest_run.uncovered_branches or "none")
            if latest_run.uncovered_lines:
                st.markdown("##### Interactive coverage explorer")
                selected_line = st.selectbox("Inspect an uncovered line", latest_run.uncovered_lines, format_func=lambda line: f"Line {line}")
                lines = (source_text or result.source).splitlines()
                start, end = max(1, selected_line - 3), min(len(lines), selected_line + 3)
                excerpt = "\n".join(f"{number:>4}  {lines[number - 1]}" for number in range(start, end + 1))
                explorer_code, explorer_tests = st.columns([1.25, 1])
                with explorer_code:
                    st.caption(f"SOURCE CONTEXT · line {selected_line}")
                    st.code(excerpt, language="python")
                with explorer_tests:
                    suggestions = [case for case in result.scenarios if selected_line in (case.target_lines or [])]
                    st.caption("SUGGESTED TEST TARGETS")
                    if suggestions:
                        for case in suggestions[:4]:
                            st.markdown(f"**{case.name}**  \n{case.reason or 'Exercise this uncovered path.'}")
                    else:
                        owner = next((fn.name for fn in result.functions if fn.start_line <= selected_line <= fn.end_line), "this path")
                        st.info(f"Add a boundary or negative case for `{owner}` that reaches line {selected_line}.")
        else:
            st.success("🎉 No uncovered lines or branches remain in the analyzed module.")

    # ── Why These Tests? tab ────────────────────────────────────────────────────
    with explain_tab:
        st.markdown("Each test below shows its category, rationale, target lines, and whether mocking was detected.")
        cat_css = {"happy": "cat-happy", "boundary": "cat-boundary", "negative": "cat-negative", "llm": "cat-llm", "hypothesis": "cat-hypothesis"}
        for case in result.scenarios:
            cat_label = case.category.replace("_", " ").title()
            cat_class = cat_css.get(case.category, "cat-llm")
            mock_badge = f'<span class="mock-badge">🎭 mock: {escape(", ".join(case.mock_patches))}</span>' if case.mock_patches else ""
            targets = f"<br><small style='color:#64748b'>Targets line(s): {case.target_lines}</small>" if case.target_lines else ""
            with st.expander(f"{case.function} · {cat_label}"):
                st.markdown(
                    f'<span class="cat-badge {cat_class}">{cat_label}</span>{mock_badge}{targets}',
                    unsafe_allow_html=True,
                )
                st.write(case.reason or "Exercises generated behavior for this function.")
                if case.arguments:
                    st.caption(f"Inputs: `{', '.join(case.arguments)}`")
                if case.expected:
                    st.caption(f"Expected: `{case.expected}`")
                if case.exception:
                    st.caption(f"Raises: `{case.exception}`")
        if result.properties:
            st.markdown("---")
            st.markdown("**Hypothesis property tests**")
            for prop in result.properties:
                with st.expander(f"{prop.function} · {prop.property_kind.replace('_', ' ').title()} (Hypothesis)"):
                    st.markdown('<span class="cat-badge cat-hypothesis">Hypothesis</span>', unsafe_allow_html=True)
                    st.write(prop.reason)
                    if prop.strategies:
                        st.caption(f"Strategies: `{', '.join(prop.strategies)}`")

    # ── Quality Score tab ───────────────────────────────────────────────────────
    with quality_tab:
        q = result.quality
        st.markdown(f"### Grade: **{q.grade}** &nbsp; ({q.overall:.1f} / 100)")
        st.markdown(f"_{q.verdict}_")
        st.markdown("---")
        cols = st.columns(5)
        cols[0].metric("Coverage Score", f"{q.coverage_score:.0f}")
        cols[1].metric("Diversity Score", f"{q.diversity_score:.0f}")
        cols[2].metric("Explainability", f"{q.explainability_score:.0f}")
        cols[3].metric("Hypothesis Score", f"{q.hypothesis_score:.0f}")
        cols[4].metric("Repair Penalty", f"-{q.repair_penalty:.0f}")
        st.markdown("---")
        st.markdown("""
        **How scores are calculated:**
        | Sub-score | Weight | Measures |
        |---|---|---|
        | Coverage | 35% | % of code lines executed |
        | Diversity | 20% | Mix of test categories (happy/boundary/negative/hypothesis) |
        | Explainability | 15% | % of tests with a rationale comment |
        | Hypothesis | 15% | Bonus for property-based tests (25 pts each, cap 100) |
        | Repair health | 15% | Deduction for auto-repaired tests (10 pts each) |
        """)

    # ── Logs tab ────────────────────────────────────────────────────────────────
    with logs_tab:
        for index, run in enumerate(result.runs, start=1):
            st.markdown(f"**Run {index}**")
            st.code(run.pytest_output, language="text")

    # ── GitHub PR ───────────────────────────────────────────────────────────────
    if repository_url:
        st.divider()
        st.subheader("Optional GitHub pull request")
        st.caption("Requires GITHUB_TOKEN with repository write access. A new branch is created; the default branch is never changed directly.")
        confirmed = st.checkbox("I reviewed the generated tests and want to create a pull request.", key="pr_confirmation")
        if st.button("Create GitHub PR", disabled=not confirmed):
            test_path = Path(selected_module).with_name(f"test_{Path(selected_module).stem}.py").as_posix()
            try:
                with st.spinner("Creating branch, committing tests, and opening pull request..."):
                    quality = getattr(st.session_state.last_result, "quality", None)
                    pull_request = create_generated_tests_pr(
                        repository_url, test_path, result.test_code, coverage,
                        quality_grade=quality.grade if quality else "",
                        quality_score=quality.overall if quality else None,
                    )
            except (RuntimeError, ValueError) as error:
                st.error(str(error))
            else:
                st.success(f"Pull request created on `{pull_request.branch}`.")
                st.link_button("Open pull request", pull_request.url)


# ── Application workspace ──────────────────────────────────────────────────────

st.set_page_config(page_title="TestGen · Developer workspace", page_icon="✳", layout="wide")
_inject_styles()
if "run_history" not in st.session_state:
    st.session_state.run_history = _load_saved_history()
valid_themes = ("Light", "Midnight", "Slate")
theme_from_url = str(st.query_params.get("theme", "Light")).title()
theme = theme_from_url if theme_from_url in valid_themes else st.session_state.get("theme", "Light")
st.session_state.theme = theme
theme_tokens = {
    "Midnight": ("#0b1020", "#141b2e", "#eef2ff", "#a8b2ca", "#7c8cff", "#1a2339", "#293653"),
    "Slate": ("#1b2330", "#263142", "#f3f6fb", "#b8c2d2", "#79a9ff", "#2d394c", "#40506a"),
}.get(theme)
if theme_tokens:
    bg, surface, text_color, muted, accent, surface_soft, line = theme_tokens
    st.markdown(
        f"<style>:root{{--ink:{text_color};--muted:{muted};--accent:{accent};--line:{line};--surface:{surface};--surface-soft:{surface_soft};--intro-bg:{bg};--page-bg:{bg};}} "
        f"[data-testid=stAppViewContainer]{{background-color:{bg};}} [data-testid=stHeader]{{background:transparent;}} "
        f"[data-testid=stMetric],.st-key-source_panel,.st-key-settings_panel,.results-placeholder{{background:{surface};color:{text_color};}} "
        f"[data-testid=stCode],[data-testid=stCode] pre,[data-testid=stCode] code{{background:{surface_soft} !important;color:{text_color} !important;}} [data-testid=stWidgetLabel] p,[data-testid=stCaptionContainer] p{{color:{muted};}} "
        f"[data-testid=stAppViewContainer] label,[data-baseweb=tab],[data-testid=stMarkdownContainer]{{color:{text_color} !important;}} "
        f"[data-testid=stRadio] label p,[data-testid=stRadio] label span,[data-testid=stFileUploader] label,[data-testid=stFileUploader] span{{color:{text_color} !important;}} "
        f"[data-testid=stFileUploader] section{{background:{surface_soft};border-color:{line};}} [data-testid=stFileUploader] button{{color:{text_color};background:{surface_soft};border-color:{line};}} "
        f"[data-testid=stBaseButton-secondary],[data-testid=stDownloadButton] button,[data-testid=stLinkButton] a{{color:{text_color} !important;background:{surface_soft} !important;border-color:{line} !important;box-shadow:none !important;}} "
        f"[data-testid=stBaseButton-secondary]:hover,[data-testid=stDownloadButton] button:hover,[data-testid=stLinkButton] a:hover{{background:{surface} !important;border-color:{accent} !important;}} "
        f"[data-baseweb=select]>div,[data-baseweb=popover],[data-testid=stSelectbox] [role=combobox]{{color:{text_color} !important;background:{surface_soft} !important;border-color:{line} !important;}} "
        f"[data-testid=stAppViewContainer]{{color-scheme:dark;}} [data-baseweb=tab-list]{{border-color:{line};}} .panel-meta{{background:{surface_soft};color:{text_color};}} "
        f".st-key-command_palette input{{background:{surface_soft};color:{text_color};border-color:{line};}} [data-testid=stAppViewContainer] input::placeholder{{color:{muted} !important;opacity:.9;}} </style>",
        unsafe_allow_html=True,
    )


@st.cache_data(ttl=15, show_spinner=False)
def _docker_ready() -> bool:
    return docker_available()


docker_ready = _docker_ready()
llm_connected = bool(os.getenv("OPENAI_API_KEY", "").strip())
planner_label = "LLM planner connected" if llm_connected else "Baseline planner ready"
intro_first_run = "intro_seen" not in st.session_state
if intro_first_run:
    st.session_state.intro_seen = True
    st.markdown(
        '<div class="intro-splash" role="status" aria-label="Loading TestGen">'
        '<div class="intro-grid"></div><div class="intro-orbit intro-orbit-a"></div><div class="intro-orbit intro-orbit-b"></div>'
        '<div class="intro-core"><span class="intro-ring"></span><div class="intro-logo" aria-hidden="true">✳</div></div>'
        '<div class="intro-name">TestGen</div><div class="intro-caption">ANALYZE&nbsp;&nbsp;•&nbsp;&nbsp;GENERATE&nbsp;&nbsp;•&nbsp;&nbsp;VALIDATE</div>'
        '<div class="intro-progress"><i></i></div>'
        '</div>', unsafe_allow_html=True,
    )
st.markdown(
    f'<header class="appbar">'
    f'<div class="brand-lockup"><div class="wordmark"><span class="logo-mark" aria-hidden="true"><span class="logo-symbol">✳</span></span><span class="wordmark-name" aria-label="TestGen"><span class="wordmark-test">Test</span><span class="wordmark-gen">Gen</span></span></div>'
    f'<span class="product-label">PYTEST WORKBENCH</span></div>'
    f'<div class="engine-state"><span class="status-kicker">ENGINE STATUS</span>'
    f'<span class="connection-dot"><i></i>{planner_label}</span></div>'
    f'</header>',
    unsafe_allow_html=True,
)
if st.session_state.get("theme_picker_url") != theme:
    st.session_state.theme_picker = theme
    st.session_state.theme_picker_url = theme
selected_theme = st.selectbox(
    "Visual theme",
    valid_themes,
    key="theme_picker",
    format_func=lambda option: f"◐  Theme · {option}",
    label_visibility="collapsed",
)
if selected_theme != theme:
    st.session_state.theme = selected_theme
    st.session_state.theme_picker_url = selected_theme
    st.query_params["theme"] = selected_theme.lower()
    if str(st.query_params.get("view", "workspace")) == "workspace":
        st.query_params["focus"] = "workspace"
    st.rerun()

components.html("""<script>(function(){const w=window.parent;if(w.__testgenK)return;w.__testgenK=true;w.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();const i=w.document.querySelector('input[aria-label="Command palette"]');if(i){i.focus();i.select();}}});})();</script>""", height=0)
active_view = str(st.query_params.get("view", "workspace"))
view_label = {"workspace": "Test workspace", "history": "Run history", "setup": "Setup & guide"}.get(active_view, "Test workspace")
workspace_tab, history_tab, setup_tab = st.tabs(
    ["Test workspace", "Run history", "Setup & guide"],
    default=view_label,
    key="primary_workspace_tabs",
    on_change=_sync_workspace_view,
)
_handle_scroll_request()

with workspace_tab:
    st.markdown(
        f'<section class="workspace-hero theme-{theme.lower()}">'
        '<div class="workspace-copy"><div class="eyebrow"><span></span>AI-ASSISTED TEST ENGINEERING</div>'
        '<h1>Turn source code into<br><em>evidence.</em></h1>'
        '<p>Generate, run, and refine a pytest suite from one focused workspace.</p></div>'
        '<div class="workflow-map" aria-label="Workflow: provide source, configure generation, review evidence">'
        '<div class="workflow-step is-active"><b>01</b><span>Provide source</span><small>File, folder, or repository</small></div>'
        '<div class="workflow-connector"></div>'
        '<div class="workflow-step"><b>02</b><span>Configure</span><small>Coverage and strategy</small></div>'
        '<div class="workflow-connector"></div>'
        '<div class="workflow-step"><b>03</b><span>Review evidence</span><small>Tests, gaps, and reasoning</small></div>'
        '</div></section>',
        unsafe_allow_html=True,
    )
    command = st.text_input("Command palette", placeholder="Ctrl K · demo · history · setup · light · midnight · slate · clear", label_visibility="collapsed", key="command_palette")
    command_name = command.strip().lower()
    if command_name in {"demo", "open demo", "try demo"}:
        if st.session_state.get("source_mode") != "Demo sample":
            st.session_state.source_mode = "Demo sample"
            st.toast("Demo source loaded")
            st.rerun()
    elif command_name in {"history", "run history"}:
        if active_view != "history":
            st.query_params["view"] = "history"
            st.rerun()
    elif command_name in {"setup", "settings", "guide"}:
        if active_view != "setup":
            st.query_params["view"] = "setup"
            st.rerun()
    elif command_name in {"light", "midnight", "slate"} and command_name.title() != theme:
        st.query_params["theme"] = command_name
        st.rerun()
    elif command_name in {"clear", "reset"} and st.session_state.get("last_command") != command_name:
        for state_key in ("last_result", "last_fingerprint", "last_selected_module", "last_repository_url", "last_source_text"):
            st.session_state.pop(state_key, None)
        st.session_state.last_command = command_name
        st.toast("Current workspace cleared")
        st.rerun()

    if not st.session_state.get("tour_dismissed"):
        with st.container(border=True, key="quick_tour"):
            st.markdown('<div class="tour-copy"><span>30-SECOND TOUR</span><b>Source → strategy → evidence</b><p>Load the demo, choose trusted local execution, then generate. Every result stays inspectable and your run history persists.</p></div>', unsafe_allow_html=True)
            tour_start, tour_close, _tour_space = st.columns([0.14, 0.14, 0.72])
            if tour_start.button("Load demo", key="tour_demo"):
                st.session_state.source_mode = "Demo sample"
                st.session_state.tour_dismissed = True
                st.rerun()
            if tour_close.button("Dismiss", key="tour_dismiss"):
                st.session_state.tour_dismissed = True
                st.rerun()
    def _select_demo():
        st.session_state.source_mode = "Demo sample"

    source_col, settings_col = st.columns([1.65, 1], gap="medium")
    project_files: dict[str, bytes] = {}
    repository_url = None
    selected_module = None
    source_valid = False
    fingerprint = None
    with source_col:
        with st.container(border=True, key="source_panel"):
            st.markdown('<div class="panel-heading"><span class="step-number">01</span><div><h2>Source code</h2><p>Choose what TestGen should understand.</p></div><span class="panel-meta">PYTHON</span></div>', unsafe_allow_html=True)
            source_mode = st.radio("Code source", ("Python file", "Project folder", "GitHub", "Demo sample"), horizontal=True, label_visibility="collapsed", key="source_mode")
            if source_mode == "Python file":
                uploaded = st.file_uploader("Upload a Python module", type="py", key="python_file", help="Maximum 2 MB per file.")
                if uploaded:
                    project_files = _project_from_uploads([uploaded])
            elif source_mode == "Project folder":
                uploaded = st.file_uploader("Upload a project folder", type=["py", "txt", "json", "yaml", "yml", "toml", "ini"], accept_multiple_files="directory", key="project_folder")
                if uploaded:
                    project_files = _project_from_uploads(uploaded)
            elif source_mode == "GitHub":
                github_url = st.text_input("Public repository URL", placeholder="https://github.com/owner/repository")
                if st.button("Load repository"):
                    st.session_state.pop("github_project_files", None)
                    st.session_state.pop("github_repository_url", None)
                    try:
                        with st.spinner("Loading repository…"):
                            st.session_state.github_project_files = load_github_repository(github_url)
                            st.session_state.github_repository_url = github_url.strip()
                    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                        st.error(str(error))
                if github_url.strip() == st.session_state.get("github_repository_url"):
                    project_files = st.session_state.get("github_project_files", {})
                    repository_url = st.session_state.get("github_repository_url")
            else:
                sample_name = st.selectbox("Choose a sample", ["grade_calculator.py", "math_complex.py", "data_parser.py", "api_client.py", "bad_syntax.py"])
                project_files = _load_sample(sample_name)
            modules = python_modules_from_files(project_files)
            if modules:
                selected_module = st.selectbox("Module to test", modules)
                source_text = project_files[selected_module].decode("utf-8-sig", errors="replace")
                try:
                    tree = ast.parse(source_text)
                    source_valid = True
                except SyntaxError as error:
                    st.error(f"Syntax error on line {error.lineno}: {error.msg}. Fix the source before generating tests.")
                st.caption(f"{len(project_files)} file(s) · {len(source_text.splitlines())} lines · {selected_module}")
                st.code(source_text, language="python", height=230)
            elif project_files:
                st.warning("No Python modules found. Choose a source containing a .py file.")
            else:
                st.markdown('<div class="source-placeholder"><span class="source-glyph">⌘</span><div><b>Bring in your source</b><p>Upload a Python module or load a maintained demo to preview it here.</p><div class="source-facts"><span>AST validation</span><span>Module discovery</span><span>Safe preview</span></div></div></div>', unsafe_allow_html=True)
                st.button("Try a demo sample", width="stretch", on_click=_select_demo)
    with settings_col:
        with st.container(border=True, key="settings_panel"):
            st.markdown('<div class="panel-heading"><span class="step-number">02</span><div><h2>Generation strategy</h2><p>Set the quality bar for this run.</p></div></div>', unsafe_allow_html=True)
            target_coverage = st.slider("Coverage target", 50, 100, 90, 5, format="%d%%", key="coverage_target")
            enable_coverage_loop = st.toggle("Improve coverage", value=True, help="Generate follow-up tests for uncovered paths.")
            enable_properties = st.toggle("Property-based tests", value=True, help="Use Hypothesis to explore generated inputs.")
            iterations = st.select_slider("Maximum iterations", options=[1, 2, 3], value=2, disabled=not enable_coverage_loop)
            st.markdown('<div class="control-divider"></div>', unsafe_allow_html=True)
            unsafe_local = st.checkbox("Run locally (trusted code only)", help="Runs the source and generated suite directly on this machine.")
            if unsafe_local:
                st.caption("Local execution selected · use reviewed, trusted code.")
            elif docker_ready:
                st.caption("Docker daemon available · isolated execution selected.")
            else:
                st.caption("Docker unavailable. Start Docker or choose local execution for trusted code.")
            can_run = source_valid and (docker_ready or unsafe_local)
            generate = st.button("Generate tests →", type="primary", width="stretch", disabled=not can_run)
            st.caption("Output: pytest suite + coverage report + test explanations")
            st.markdown('<div class="output-contract"><span>OUTPUT CONTRACT</span><b>Runnable tests</b><b>Coverage evidence</b><b>Readable reasoning</b></div>', unsafe_allow_html=True)

    if selected_module:
        digest = hashlib.sha256()
        for name, content in sorted(project_files.items()):
            digest.update(name.encode())
            digest.update(content)
        fingerprint = (digest.hexdigest(), selected_module, target_coverage, iterations, enable_properties, enable_coverage_loop, unsafe_local)
    if generate and selected_module:
        st.session_state.pop("last_result", None)
        st.session_state.pop("pr_confirmation", None)
        try:
            with tempfile.TemporaryDirectory(prefix="testgen-project-") as directory:
                project_root = Path(directory)
                write_files(project_root, project_files)
                with st.status("Generating and validating your test suite…", expanded=True) as status:
                    progress_bar = st.progress(0, text="Starting the test pipeline")
                    timeline_slot = st.empty()
                    timeline_events: list[tuple[str, str]] = []
                    def _on_progress(stage: str, detail: str, value: float) -> None:
                        if not timeline_events or timeline_events[-1][0] != stage:
                            timeline_events.append((stage, detail))
                        progress_bar.progress(min(100, int(value * 100)), text=detail)
                        items = "".join(f'<div class="generation-step is-done"><i></i><span><b>{escape(name)}</b><small>{escape(copy)}</small></span></div>' for name, copy in timeline_events[-5:])
                        timeline_slot.markdown(f'<div class="generation-timeline">{items}</div>', unsafe_allow_html=True)
                    agent_options = dict(source_root=project_root, enable_properties=enable_properties,
                                         enable_coverage_loop=enable_coverage_loop, target_coverage=float(target_coverage))
                    if "progress_callback" in inspect.signature(run_agent).parameters:
                        agent_options["progress_callback"] = _on_progress
                    result = run_agent(project_root / selected_module, iterations,
                                       "local" if unsafe_local else "docker", **agent_options)
                    st.write(f"Finished {len(result.runs)} test run(s).")
                    status.update(label="Suite ready for review" if result.runs[-1].passed else "Suite needs attention", state="complete" if result.runs[-1].passed else "error", expanded=False)
        except (RuntimeError, OSError, ValueError, SyntaxError, subprocess.TimeoutExpired) as error:
            st.error(f"Generation could not finish: {error}")
        else:
            st.session_state.last_result = result
            st.session_state.last_fingerprint = fingerprint
            st.session_state.last_selected_module = selected_module
            st.session_state.last_repository_url = repository_url
            st.session_state.last_target_coverage = float(target_coverage)
            st.session_state.last_source_text = source_text
            st.session_state.show_success_motion = result.runs[-1].passed
            history = st.session_state.get("run_history", [])
            history.insert(0, {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "module": selected_module, "target": float(target_coverage), "result": result, "source": source_text})
            st.session_state.run_history = history[:20]
            _save_history(st.session_state.run_history)
            st.query_params["view"] = "workspace"
            st.query_params["focus"] = "report"
            st.rerun()

    if "last_result" in st.session_state:
        st.markdown('<div id="testgen-report-anchor" class="report-anchor"></div>', unsafe_allow_html=True)
        st.divider()
        if st.session_state.pop("show_success_motion", False):
            st.markdown('<div class="success-motion" role="status"><span>✓</span><div><b>Suite validated</b><small>Tests, coverage, and reasoning are ready to inspect.</small></div><i></i></div>', unsafe_allow_html=True)
        if fingerprint != st.session_state.get("last_fingerprint"):
            st.info("Showing the previous run. Your source or settings have changed; generate again for an updated report.")
        _render_results(st.session_state.last_result, st.session_state.get("last_repository_url"), st.session_state.get("last_selected_module", "generated_module.py"), st.session_state.get("last_target_coverage", 90.0), st.session_state.get("last_source_text", ""))
    else:
        st.markdown('<section class="results-placeholder"><div class="result-heading"><span class="step-number">03</span><div><b>Review generated evidence</b><p>Your suite, coverage gaps, and reasoning will arrive here after a validated run.</p></div></div><div class="result-preview" aria-hidden="true"><span><i></i>Test suite</span><span><i></i>Coverage map</span><span><i></i>Reasoning</span></div><span class="waiting-label">AWAITING SOURCE</span></section>', unsafe_allow_html=True)

with history_tab:
    st.header("Run history")
    st.caption("Your 20 most recent runs are saved on this device and restored after refresh or restart.")
    history = st.session_state.get("run_history", [])
    if not history:
        st.info("No runs yet. Generate a suite in Test workspace to start your history.")
    else:
        rows = [{"Time": item["time"], "Module": item["module"], "Target": f'{item["target"]:.0f}%', "Coverage": f'{float(_history_value(item, "coverage")):.1f}%' if _history_value(item, "coverage") is not None else "Unavailable", "Status": "Passed" if _history_value(item, "passed") else "Failed", "Quality": f'{float(_history_value(item, "quality") or 0):.0f}/100'} for item in history]
        _render_history_table(rows)
        choice = st.selectbox("Inspect a previous suite", range(len(history)), format_func=lambda i: f'{history[i]["time"]} · {history[i]["module"]}', key="history_choice")
        saved = history[choice]
        history_view = st.radio("View", ("Saved suite", "Diff vs latest"), horizontal=True, key="history_view")
        if history_view == "Diff vs latest" and "last_result" in st.session_state:
            diff = "".join(difflib.unified_diff(str(_history_value(saved, "test_code") or "").splitlines(True), st.session_state.last_result.test_code.splitlines(True), fromfile="saved suite", tofile="latest suite"))
            st.code(diff or "No changes between these suites.", language="diff", height=350)
        else:
            st.code(str(_history_value(saved, "test_code") or ""), language="python", height=350)
        st.download_button("Download saved suite", str(_history_value(saved, "test_code") or ""), file_name=f'test_{Path(str(saved["module"])).stem}.py', mime="text/x-python", key="history_download")

with setup_tab:
    st.header("Set up your workspace")
    st.caption("The baseline generator works without an API key. Add connections when you need them.")
    docker_col, connections_col = st.columns(2)
    with docker_col:
        with st.container(border=True):
            st.subheader("Execution environment")
            st.write("Docker daemon available" if docker_ready else "Docker is not available")
            st.write("Start Docker Desktop and build the sandbox from this project directory:")
            st.code("docker build -t testgen-sandbox:latest .", language="bash")
            if st.button("Refresh Docker status"):
                _docker_ready.clear()
                st.rerun()
            st.caption("For reviewed demo code, local execution is available in Generation settings.")
    with connections_col:
        with st.container(border=True):
            st.subheader("Planner & GitHub")
            st.write("OpenAI connected" if llm_connected else "Rule-based planner active")
            st.write("GitHub token configured" if os.getenv("GITHUB_TOKEN", "").strip() else "GitHub token not configured")
            st.write("Copy .env.example to .env and configure OPENAI_API_KEY or GITHUB_TOKEN. Restart the app after editing.")
            st.caption("A repository run offers PR creation after you review the generated suite.")
    with st.container(border=True):
        st.subheader("Visual theme")
        st.write(f"Current appearance: **{theme}**")
        st.caption("Use the Visual theme menu in the workspace header to switch between Light, Midnight, and Slate.")
    with st.expander("How to read a test report", expanded=True):
        st.write("1. Check the test status and run logs for failures.\n2. Read generated assertions and explanations.\n3. Inspect coverage gaps and any auto-repairs.\n4. Download the complete suite to retain imports and fixtures.")
        st.caption("Coverage and quality scores are useful signals; they do not establish correctness. Run comparisons start with the first generated suite.")

st.markdown('<div class="workspace-footer"><span>✳ TestGen <b> / </b> Python test engineering</span><span>Analyze · Generate · Validate · Improve</span></div>', unsafe_allow_html=True)
