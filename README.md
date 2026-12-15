# GHOST — Autonomous Digital Employee

From a high-level objective to verified work.

GHOST is a Python project for an AI assistant that will plan tasks, choose
tools and deliver work that a user can check.

## Problem and objectives

Preparing a research brief can involve searching several sources, checking
claims, compiling a spreadsheet and drafting a report. Each handoff gives
errors a chance to spread. GHOST aims to keep evidence attached to each
step, recover from routine failures and let the user control external actions.

## Development status

Day 1, Phase 2, Step 7 adds local configuration and dependency checks. It includes a static
Streamlit entry point, optional environment settings, package boundaries
and an offline import test. The dashboard cannot accept or execute tasks.
All agents, integrations, persistence and deployment are planned.

## Planned features and roadmap

- **P0** — Decompose objectives, choose tools dynamically, research with
  source links and produce Excel, Word and PDF files. Verify outputs, show
  live progress, bound retries and deploy with authentication and quotas.
- **P1** — Add specialised employees, persistent memory, task history,
  human approval, Google Sheets, Gmail and scheduled runs.
- **P2** — Explore MCP, Playwright, multi-agent collaboration, advanced
  retrieval and further enterprise integrations.

## Technology stack and architecture

Python 3.12 is the target runtime. Streamlit will pass objectives to a
LangGraph workflow. Pydantic will validate structured Gemini responses.
Tools will use Tavily for research and openpyxl, python-docx and ReportLab
for documents. Supabase will store user-scoped history. GitHub Actions will
run checks and schedules, with Streamlit Community Cloud hosting the UI.

See the [architecture proposal](docs/ARCHITECTURE.md) for boundaries and
failure handling.

## Local setup

From the repository root, use Python 3.12. Create a virtual environment
with `python3.12 -m venv .venv` only if one does not already exist.

```sh
source .venv/bin/activate
python --version
python -B -m unittest tests.test_smoke
```

The smoke test needs no third-party packages or credentials. For a
full setup, install the dependencies, run Pytest and launch the preview.

```sh
python -m pip install -r requirements.lock.txt
python -m pytest
python -m streamlit run app.py
```

The lock file records the local Python 3.12 ARM64 installation.
`requirements.txt` lists direct dependencies. Verify cloud compatibility
separately. The preview needs no credentials. If absent, create a local
`.env` from `.env.example`. Calling `ghost.config.load_settings()` reads the
project file without interpolation or changes to the process environment.
Process variables win, even when empty. Empty settings become `None`.
Only unwrap masked values with `get_secret_value()` at a provider boundary.

## Security considerations

Keep secrets out of Git, logs and UI messages. Use environment variables or
deployment secret managers. Never enable paid billing. Treat retrieved
content as untrusted. Keep consequential actions disabled until a human can
review and approve the exact action. Restrict generated files to authorised
task directories under `outputs/` and exclude sensitive data from `logs/`.
Neither directory belongs in Git. Follow [AGENTS.md](AGENTS.md) for the
development and release rules.
