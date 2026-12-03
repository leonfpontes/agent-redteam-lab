.PHONY: setup check format lint typecheck test cov serve docker-check

# Installs the locked dependencies and points git at .githooks (gitleaks before each commit).
setup:
	uv sync --locked
	git config core.hooksPath .githooks

# What CI runs and what everyone runs before finishing: format, lint, types, tests with coverage.
check:
	uv run ruff format --check
	uv run ruff check
	uv run mypy
	uv run pytest --cov --cov-report=term-missing

format:
	uv run ruff format
	uv run ruff check --fix

lint:
	uv run ruff check

typecheck:
	uv run mypy

test:
	uv run pytest

# make serve PORT=8787
serve:
	uv run redteam-lab serve $(if $(PORT),--port $(PORT))

# Builds the image and checks /health from the container, on DOCKER_PORT (default 8090).
docker-check:
	./scripts/docker-check.sh
