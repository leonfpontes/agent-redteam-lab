# 0001 · Python 3.14 with uv, FastAPI, ruff, mypy strict and pytest

- **Date:** 2026-12-03 · **Status:** accepted

## Context

The agent is built with LangGraph, a Python framework, and the API runs as a container on Cloud
Run. The repository will be public, so a reader must be able to clone it and run every check with
one tool and one command.

## Decision

- **Python 3.14**, pinned in `.python-version`, `requires-python` and the Dockerfile. 3.15 is two
  months old; 3.14 has wheels for every dependency we plan and is supported until 2030.
- **uv** for Python, the virtual environment, dependencies and the lockfile (`uv.lock`), and the
  `uv_build` backend with a `src/` layout.
- **FastAPI** with **uvicorn** for the API.
- **ruff** for formatting and lint (with the security rules), **mypy** in strict mode,
  **pytest** with **pytest-cov** and an 80% floor.
- A two-stage **Dockerfile**: uv installs the locked dependencies, and the final image runs as a
  non-root user.

## Alternatives dropped

- Poetry, or pip with requirements files: slower, and a second tool to install Python.
- Python 3.15: newest, but some dependencies may still lack wheels for it.
- Flask: no typed request and response models, which the API contract and the tools need.

## Consequences

- One command proves everything: `make check`, which CI also runs.
- Moving to Python 3.15 means changing the three places together; a test fails otherwise.
- Every dependency change must commit `uv.lock`; CI runs `uv sync --locked`.
