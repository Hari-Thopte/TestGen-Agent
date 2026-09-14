# TestGen — redesigned workspace

The existing Python/Streamlit app now has a teal and white interface, sidebar settings, source previews, immediate sample selection, syntax validation, searchable generated tests, and clearer coverage reports.

The latest pass adds a first-load TestGen intro animation: the mark rotates into place with orbit lines, then fades into the workspace. It runs once per browser session, respects `prefers-reduced-motion`, and does not delay controls on later reruns.

## Run on Windows

Open PowerShell in this directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

Open http://localhost:8501. Select **Demo sample** to start with `grade_calculator.py`. Start Docker and build the sandbox (`docker build -t testgen-sandbox:latest .`), or select **Run locally (trusted code only)** for a sample you have reviewed. Click **Generate tests →**.

No API key is needed for baseline generation. To enable the LLM planner or GitHub PR integration, copy `.env.example` to `.env` and fill in your own credentials. Credentials from the original archive are excluded from this deliverable; the original ZIP is unchanged.

## What changed

- Responsive workspace, consistent theme, simpler typography, and sidebar generation settings.
- Source preview, automatic sample loading, and syntax-error feedback before execution.
- Searchable test blocks with native copy controls; full-suite downloads retain imports and decorators.
- Honest generation status, failure messages, repair-review notices, and stale-result warnings.
- Reports retain the target used for their run. Missing coverage is labeled unavailable, and absent coverage no longer implies no gaps.
- Coverage selects the requested source module instead of the first file in the coverage report.
- Actual pytest passed counts replace counting occurrences of the word “passed.”
- Added the missing `python-dotenv` dependency and raised Streamlit's minimum to 1.49 for directory upload support. See [Streamlit uploader documentation](https://docs.streamlit.io/develop/api-reference/widgets/st.file_uploader).

## Validation

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

Five tests passed with Python 3.13 and Streamlit 1.63.0: missing/zero coverage, pytest summary parsing, correct source-module coverage, a real baseline sample generation with report rendering and stale-setting detection, and blocked generation for invalid syntax. Desktop and narrow layouts were visually inspected.

Docker execution, paid LLM generation, and live GitHub PR creation were not exercised. CSS customizations should be checked when upgrading Streamlit.

Read `IMPROVEMENTS.md` for the next development priorities.
