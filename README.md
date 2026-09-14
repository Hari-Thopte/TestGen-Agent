> **Updated UI:** Start with [START_HERE.md](START_HERE.md) for setup, verified changes, and validation. See [IMPROVEMENTS.md](IMPROVEMENTS.md) for known limitations and priorities. The original overview below describes the original project; the coverage comparison is now a run table rather than a donut chart.

# 🧪 TestGen Agent

**TestGen Agent** is an intelligent, agentic Python test generation platform. It automatically writes, executes, and refines unit tests for your Python modules using a combination of LLM-based behavioral inference, deterministic edge-case generation, and Property-Based Testing (Hypothesis).

Unlike traditional test generators that just spit out one-shot code, TestGen uses a **Smart Coverage Improvement Loop**: it runs the generated tests in a secure Docker sandbox, analyzes the coverage gaps (`missing_lines` and `missing_branches`), and iteratively writes follow-up tests to hit exactly those missing paths.

---

## ✨ Unique Features

- 🧬 **Powered by Strands Agents SDK:** Built on top of the Strands Agents SDK to seamlessly orchestrate the multi-step reasoning, tool execution, and code synthesis loop.
- 🔄 **Smart Coverage Loop:** Generates tests → runs them → measures coverage → generates *targeted* tests for uncovered lines.
- 🤯 **Hypothesis Property Tests:** Automatically detects complex functions and writes property-based tests (e.g., `generic_invariant`, `idempotent_string`, `sorted_permutation`) to flood the function with random edge cases.
- 💡 **Explainable Tests:** Every generated test block includes a clear markdown-style comment explaining *why* the test was generated, what the inputs are, and what it expects.
- 🏆 **Quality Score Dashboard:** Tests aren't just graded on coverage. The agent computes a comprehensive Quality Score based on Coverage (35%), Diversity (20%), Explainability (15%), Hypothesis Usage (15%), and Auto-Repair Health (15%).
- 🎭 **Mock & Class Detection:** Automatically detects top-level classes (to generate method tests) and spots dependencies (like `requests` or `os.getenv`) to automatically set up `@mock.patch` boilerplates.
- 🛡️ **Secure Docker Sandbox:** Generated code is executed in a read-only, network-isolated Docker container (`testgen-sandbox:latest`) to protect your host machine from malicious or destructive generated code.

---

## 🚀 Quick Start

### 1. Requirements
- Python 3.10+
- Docker (optional but highly recommended for secure execution)

### 2. Installation
```bash
# Clone the repository
git clone https://github.com/your-org/TestGen.git
cd TestGen

# Install dependencies
pip install -r requirements.txt

# (Optional) Build the secure execution sandbox
docker build -t testgen-sandbox:latest .
```

### 3. API Keys (Optional but Recommended)
TestGen falls back to a purely deterministic rule-based generator if no keys are provided. For the full "agentic" experience, provide an OpenAI key:
```bash
export OPENAI_API_KEY="sk-..."

# Optional: GitHub token to enable the "Create PR" feature in the UI
export GITHUB_TOKEN="ghp_..."
```

### 4. Running the UI
The easiest way to experience TestGen is through the interactive Streamlit dashboard:
```bash
python -m streamlit run streamlit_app.py
```
Open `http://localhost:8501` to use the premium drag-and-drop UI, view the before/after coverage donut chart, and explore the quality dashboard.

### 5. Running the CLI
If you prefer the terminal or want to integrate TestGen into a CI/CD pipeline:
```bash
# Secure mode (requires Docker)
python main.py samples/math_complex.py --target-coverage 95 --write-tests test_math.py

# Unsafe local mode (faster, but runs code directly on your machine)
python main.py samples/math_complex.py --unsafe-local --write-tests test_math.py
```

---

## 🏗️ Architecture

1. **Analyzer (`analyzer.py`):** Parses the AST to extract function signatures, required parameters, branch lines, return annotations, classes, and external mock dependencies.
2. **Planner (`llm.py`):** If an API key is present, a structured JSON request is sent to the LLM to infer behavioral specs, happy-path, boundary, and negative scenarios.
3. **Generator (`test_generator.py`):** Converts the planned scenarios (and deterministic fallback scenarios) into syntactically valid `pytest` code, including `st.data()` strategies for Hypothesis properties.
4. **Runner (`runner.py`):** Copies the module and tests into a temporary workspace and executes `coverage run -m pytest` inside the isolated Docker container.
5. **Agent Loop (`agent.py`):** Coordinates the flow. If a test fails, it attempts a heuristic auto-repair. If coverage is below target, it reads the `coverage.json` output and triggers the Generator again with the specific missing lines.

---

## 📝 Demo Samples Included
- `math_complex.py` — Perfect for watching the Smart Coverage Loop hit nested tax brackets.
- `api_client.py` — Demonstrates automatic `@mock.patch` generation for `requests` and `os.getenv`.
- `data_parser.py` — Demonstrates string processing property tests and custom exception handling.
- `bad_syntax.py` — Shows how the agent gracefully handles input modules with syntax errors.