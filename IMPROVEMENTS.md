# TestGen improvement roadmap

## September 2026 workspace refresh

- Light, Midnight, and Slate share one token-based component system, including uploaders, secondary actions, popovers, code blocks, and expanders.
- The theme selector has a reserved header lane and no longer overlaps engine status.
- Startup, logo hover, and successful-run motion are short, purposeful, and disabled when reduced motion is requested.
- The command field supports Ctrl/Cmd+K and executes demo, navigation, theme, and clear actions.
- Generation reports live pipeline stages from analysis through scoring.
- Results include source/test comparison and an interactive uncovered-line explorer with suggested test targets.
- Up to 20 run summaries and generated suites persist in `.testgen/history.json`; the history directory is excluded from packages and version control.
- New users receive a dismissible 30-second tour with a working demo shortcut.

The project already has an interesting core: AST analysis, explainable pytest generation, property-based tests, and an iterative coverage loop. The next investment should make generated results more trustworthy before adding more UI features.

## 1. Make auto-repair conservative — highest priority

In `repair.py`, failed assertions can be converted into expected exceptions based on observed output, or removed. This can make a suite pass while hiding a defect in the source. Keep the original case, show the proposed change, and require explicit acceptance. Match failures to exact pytest node IDs rather than broad regular expressions. Add regression examples in which the implementation is deliberately wrong and verify that it stays flagged.

## 2. Keep reported scenarios aligned with executed code

In `agent.py`, follow-up scenarios or properties can be appended at the end of the final allowed iteration without being rendered and executed again. The returned scenario list and quality score may then describe more tests than the downloaded code contains. Add follow-up cases only when another iteration is available, or store an immutable snapshot of the exact suite that produced each run.

## 3. Harden project intake and execution

In `project_source.py`, validate Windows drive-qualified paths and alternate data streams, and verify every resolved destination stays inside the workspace. Reject symlinks when cloning; cap total project bytes as well as individual files. Surface an explicit warning if a repository exceeds limits instead of silently truncating it. In `runner.py`, clean temporary workspaces in `finally`, including timeout failures. Check that the Docker image exists, not only that the daemon is running.

## 4. Measure useful assertions, not just coverage

The quality score rewards category counts and property-test counts. A high score does not establish that assertions can catch bugs. Add mutation testing to assess whether deliberately changed implementations fail, flag assertion-free tests, and distinguish line coverage from branch coverage. Preserve a measured baseline from the project's existing suite so improvement can be compared against real starting coverage.

## 5. Add a run history and exportable reports

Save source hashes, settings, exact generated suites, repairs, timing, and coverage for each run. Let users compare runs and download JSON/HTML reports. Start with local SQLite persistence and an explicit retention control. A project-wide batch mode would make folder and GitHub imports more valuable than selecting one module at a time.

## 6. Improve the long-running workflow

Expose real pipeline events from the agent to the UI, then add cancellation and background jobs. Track LLM request costs, timeouts, and retry limits. Keep API keys out of logs and scope user data if this becomes a hosted multi-user service.

## 7. Expand the test suite and CI

The five added checks cover this UI/reporting change. Expand to package imports, classes requiring constructor arguments, async functions, mocks, timeouts, and malformed LLM responses. Run against supported Python versions and both the minimum and selected Streamlit versions. Add a Docker smoke test before releases.

Suggested order: repair integrity → exact run snapshots → intake/execution reliability → assertion quality → saved history and batch generation.
