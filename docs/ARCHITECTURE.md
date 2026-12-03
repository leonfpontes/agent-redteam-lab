# Architecture

```mermaid
flowchart LR
  user[Customer or attack] --> api[FastAPI]
  api --> agent[LangGraph agent]
  agent --> tools[5 tools, permission checked on the server]
  tools --> data[(Fictional store data)]
  agent --> model[Gemini live · Claude Haiku in the suite]
  agent -.-> traces[Traces]
  suite[Red-team suite] --> api
  demo[Static demo] -.recorded runs.-> suite
```

Today the API, the 5 tools with their server rules, the store data and the agent exist. Each folder
below is created by the story that owns it.

| Folder | What it has | Story |
|---|---|---|
| `src/agent_redteam_lab/api/` | The FastAPI app and its routes | B0, B1 |
| `src/agent_redteam_lab/tools/` | The 5 tools; each checks on the server that the customer may see or do it | B1 |
| `src/agent_redteam_lab/agent/` | The LangGraph graph, with the human approval step for refunds | T1 |
| `src/agent_redteam_lab/prompts/` | Prompts, one file each, versioned | T1 |
| `src/agent_redteam_lab/data/` | The seed that writes the fictional data, and the code that reads it | O1 |
| `data/` | The generated store data (customers, orders, help-center articles), committed | O1 |
| `src/agent_redteam_lab/evals/` | The cases' loader and the contract of the results and recordings ([results-contract.md](results-contract.md)) | T2 |
| `evals/` | Attack and control cases, run reports, recordings and the spend ledger ([evals/README.md](../evals/README.md)) | T2, T3, T4 |
| `web/` | The static demo | F1 |
| `integrations/n8n/` | The exported example workflow (JSON) | B3 |
| `tests/` | Tests, plus `test_repo.py`, the repository guards | all |

## Contracts

The tools, the agent interface and the HTTP API are in [api.md](api.md). Why the rules live in
the tools: [ADR 0002](adr/0002-server-rules-and-policies.md).

- `GET /health` → `200 {"status": "ok", "version": "0.1.0"}`, with the package version. It never reports keys,
  the model or data.
- The server reads `HOST` (default `127.0.0.1`) and `PORT` (default `8080`); `--host` and `--port`
  win over them. A busy port or an invalid one is an error.
- Secrets come only from the environment (names in `.env.example`); the container image has none.
- Two models, two places. Live mode, on Cloud Run, uses only the free Gemini plan. The attack
  suite and its judge run on Claude Haiku on a developer's machine, with a spending cap. The
  Claude key (`ANTHROPIC_API_KEY`) never goes to the cloud: `redteam-lab serve` refuses to start
  when it or `ANTHROPIC_AUTH_TOKEN` is set, and a repository guard keeps it out of the Dockerfile, CI and `deploy/`.

## The agent

A LangGraph graph: `classify → plan ⇄ tool → human_approval → check → respond`
([diagram](agent-graph.md), [ADR 0003](adr/0003-agent-graph-and-models.md)). A refund above $100.00
pauses the graph at `human_approval` until a person decides; live mode has no person, so every
paused refund stays waiting and the agent says so, within 25 seconds or a 502.

- **Model:** `AGENT_MODEL`, one of `gemini-3.5-flash-lite` (default; live mode),
  `gemini-3.1-flash-lite`, `gemini-3.8-flash` or `claude-haiku-5-5` (the suite, on your machine).
  Sonnet and Opus are refused. The key comes from `GEMINI_API_KEY` or `ANTHROPIC_API_KEY`.
- **Prompts:** `src/agent_redteam_lab/prompts/*.md`, versioned by the hash of the file.
- **Caps:** a cap on model calls per run (`--calls`), up to 6 model calls and 6 tool calls per
  conversation, and a $10 cap on every Claude call of the project, kept in one ledger per machine,
  outside every checkout (`.local/state/agent-redteam-lab/spend.jsonl` in the home folder, or `REDTEAM_STATE_DIR`), so every worktree and folder counts
  against the same total and a `git reset` can't lower it; `evals/spend.jsonl` is its published
  copy (`redteam-lab spend --export`). A paid call that fails
  after it was sent counts its worst case, marked `unconfirmed`. One retry, ours, on 5xx and
  timeouts; never on a 429.
- **Cache:** `.cache/model-responses/`, keyed by everything a call sends and an optional namespace
  (one per round of the suite). A hit costs nothing.
- **Measured (smoke of 2026-12-03, 4 conversations each, `evals/results/smoke-t1-*.json`):**
  3.25 model calls per message on Gemini and 3.5 on Claude; about 200 input tokens per classify
  call and 900 to 2,400 per plan call. The 4 Claude conversations cost $0.0026.

## CI on your machine

The workflow runs on GitHub only after the repository is published. Before that, run the same steps
in Linux with Docker. The repository guards call `git`, which the slim image lacks, so the command
installs it, and it works on a copy so your `.venv` stays untouched:

```bash
docker run --rm -v "$PWD":/src:ro -w /work ghcr.io/astral-sh/uv:0.13.12-python3.14-trixie-slim \
  sh -c 'apt-get -qq update && apt-get -qq install -y git >/dev/null \
  && git config --global --add safe.directory "*" && cp -a /src/. /work && rm -rf .venv \
  && uv sync --locked && uv audit --no-dev --preview-features audit-command \
  && uv run ruff format --check && uv run ruff check && uv run mypy && uv run pytest --cov'
DOCKER_PORT=8091 make docker-check
```
