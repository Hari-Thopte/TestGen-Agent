from pathlib import Path
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def _sample_picker(app):
    return next(selectbox for selectbox in app.selectbox if selectbox.label == "Choose a sample")


def test_sample_generation_and_stale_results(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("GITHUB_TOKEN", "")
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not app.exception
    app.radio[0].set_value("Demo sample").run()
    assert not app.exception
    assert _sample_picker(app).value == "grade_calculator.py"
    app.checkbox[0].check().run()
    generate = next(button for button in app.button if button.label == "Generate tests →")
    generate.click().run()
    assert not app.exception
    result = app.session_state["last_result"]
    assert result.runs[-1].passed
    assert "def test_" in result.test_code
    assert len(app.tabs) == 9
    assert len(app.session_state["run_history"]) == 1
    assert app.session_state["run_history"][0]["result"].test_code == result.test_code
    app.slider[0].set_value(75).run()
    assert any("previous run" in item.value for item in app.info)
    assert app.session_state["last_target_coverage"] == 90


def test_syntax_error_prevents_generation(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    app.radio[0].set_value("Demo sample").run()
    _sample_picker(app).set_value("bad_syntax.py").run()
    assert not app.exception
    assert any("Syntax error" in item.value for item in app.error)
    assert next(button for button in app.button if button.label == "Generate tests →").disabled


def test_empty_workspace_demo_shortcut(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception
    assert next(button for button in app.button if button.label == "Generate tests →").disabled
    next(button for button in app.button if button.label == "Try a demo sample").click().run()
    assert not app.exception
    assert app.radio[0].value == "Demo sample"
    assert _sample_picker(app).value == "grade_calculator.py"
