# AGENTS.md

Rules for any coding agent (Claude Code, Codex, Cursor, Copilot…) in this repository.
The repository will be public: everything in it is in English, and no client, personal or internal
team data goes in. All store data is fictional. Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Commands

```bash
make setup                          # uv sync --locked; points git at .githooks (gitleaks)
make check                          # format + lint + types + tests with coverage: required before you finish
uv run pytest tests/test_api.py     # one test file
uv run pytest -k health             # tests by name
make format                         # ruff format, then ruff check --fix
make serve PORT=8787                # the API on 127.0.0.1, on your own port
DOCKER_PORT=8091 make docker-check  # the image builds and answers /health
uv add <package>                    # a dependency (uv add --dev for tools); commit uv.lock with it
uv run redteam-lab ask "Hi"         # one message to the agent; needs GEMINI_API_KEY (or Claude's, locally)
uv run redteam-lab smoke --calls 15 # 4 real conversations under a call cap
```

## What the code doesn't tell you

- Several people and agents run servers on the same machine. Every server takes `--port` or
  `PORT` and fails on a busy port (uvicorn exits with code 3; it never takes the next port). Stop
  the servers you started when you finish.
- Locally the API listens on `127.0.0.1`. Only the container sets `HOST=0.0.0.0` (Cloud Run).
- The public endpoint has no `/docs` or `/openapi.json`. The contract is in `docs/ARCHITECTURE.md`.
- The model's free tier counts requests per project and per day. Tests never call the model:
  they use recorded or fake responses (`agent_redteam_lab.agent.fake.ScriptedModel`).
  `tests/conftest.py` blocks every connection that isn't loopback, so a test that reaches for a
  real API fails at once. A test that must call a real model is marked `@pytest.mark.paid` and
  runs only with `REDTEAM_PAID_TESTS=1`.
- Prompts live in `src/agent_redteam_lab/prompts/`, never in code; changing one changes its
  version in every trace and misses the cache.
- Every Claude call is written to the machine's ledger, `.local/state/agent-redteam-lab/spend.jsonl` in the home folder (or
  `REDTEAM_STATE_DIR`), outside every checkout, and counts against the project's $10 cap. All
  worktrees share it. `redteam-lab spend` shows it, `--merge FILE` adds an older ledger without
  counting a line twice, `--export` writes the published copy `evals/spend.jsonl`; commit that
  copy with the results it paid for. Tests never write to the ledger: `tests/conftest.py` points
  it and the cache at a scratch folder. One paid run at a time: a second one stops
  (`spend.jsonl.lock`, next to the ledger).
- The demo reads only files that follow `src/agent_redteam_lab/evals/contract.py`. After changing
  it, run `uv run python -m agent_redteam_lab.evals.contract` to regenerate `docs/schemas/`.

## Rules

- No internal names, clients, private projects or personal e-mail addresses anywhere in the
  repository; fictional e-mails use `example.com` (test: `tests/test_repo.py`, no exceptions).
- Tests read only files that are in the repository (test: `tests/test_repo.py`).
- Never read, print or commit secrets (`.env*`, keys). A new variable goes in `.env.example` with no
  value. gitleaks runs before each commit (`.githooks/pre-commit`) and in CI.
- One Python version everywhere: `.python-version`, `requires-python` and the Dockerfile (test).
- mypy runs in strict mode on `src/` and `tests/`. Coverage stays at 80% or more.
- Decisions that are hard to undo get an ADR in `docs/adr/`.

## Done means

1. `make check` passes.
2. `make docker-check` passes when the change touches the API, the Dockerfile or dependencies.
3. `docs/` updated if a route, contract, command or variable changed.
4. One line in `CHANGELOG.md`.

## Traps already paid for

| Symptom | Cause |
|---|---|
| A commit shows a personal e-mail | A new clone doesn't carry the local `git config user.email`; set the GitHub noreply right after cloning |
| CI fails on Linux where macOS passed | Run the checks in Linux before a push (`docs/ARCHITECTURE.md`, "CI on your machine") |
| The repository guards fail in a slim container | They call `git`; install it in the container (same doc) |
| Live mode replied with nothing and a run stayed in memory | The model asked for a second large refund after the first pause; resume every pause (`resume_until_done`) |
| After an approval, an earlier tool result showed the refund | Gemini call ids were made up per turn (`local-0` twice) and the decision was matched by call id; match by `approval_id` |
| The spending cap started from $0 | `evals/spend.jsonl` was a path relative to the working folder; then one ledger per checkout. The ledger is the machine's now, outside every checkout |
| `uv audit` prints an "experimental" warning | It is a preview command in uv 0.13; pass `--preview-features audit-command` |
| Importing LangGraph fails the tests with a DeprecationWarning | `langsmith` calls `asyncio.iscoroutinefunction` on Python 3.14; `pyproject.toml` ignores only that warning, from that module |
| A refund was issued but the customer never heard of it | The model failed on the turn after; once a refund or ticket exists, the reply is built from the tools' results (`effects`, `decided`) |
| A test called a real API with a fake key (401) | A broken guard let a fake model fall through to the real one; tests have no network now |
| A new model "costs" nothing | It isn't priced: `cost_usd` refuses a model that is neither in `PRICES` nor in `FREE_MODELS` |
| A layout test saw a figure kept for screen readers as text on screen | `sr-only` text still has its full-width layout boxes; skip text inside a box 1 px wide (`linesOf` in `web/e2e/demo.e2e.ts`) |

## Publishing

Nothing is published (GitHub, Cloud Run, Vercel) before the owner's final approval.
