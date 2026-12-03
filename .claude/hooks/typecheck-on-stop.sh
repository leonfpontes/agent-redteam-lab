#!/usr/bin/env bash
# Runs the type check when the session ends, only if it changed Python code.
cd "$CLAUDE_PROJECT_DIR" || exit 0
git status --porcelain | grep -qE '\.py$' || exit 0
uv run --quiet mypy >&2 || exit 2
