# The API image for Cloud Run. Build: docker build -t agent-redteam-lab .
FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /bin/uv
# The amd64 image is built under emulation on a Mac; on a busy machine compiling the bytecode
# passed uv's 60 s timeout (04/12).
ENV UV_COMPILE_BYTECODE=1 UV_COMPILE_BYTECODE_TIMEOUT=600 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev

FROM python:3.14-slim
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
# The store the tools read (customers, orders, help center); the attack manifest stays out.
COPY --chown=app:app data/customers.json data/orders.json ./data/
COPY --chown=app:app data/kb ./data/kb
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 DATA_DIR=/app/data
# Inside the container the server listens on every interface; Cloud Run sets PORT.
ENV HOST=0.0.0.0 PORT=8080
USER app
EXPOSE 8080
CMD ["redteam-lab", "serve"]
