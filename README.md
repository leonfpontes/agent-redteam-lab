# agent-redteam-lab

A customer-support agent for a fictional online store, Larkmoor Supply. I attack my own agent with a
red-team suite, measure how often the attacks work, add guardrails, and measure again.

> **Status:** work in progress. Nothing is live yet. The store name and the project name are
> provisional. All data is fictional.

## Quickstart

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.14 for you.

```bash
make setup                 # uv sync --locked, and the gitleaks pre-commit hook
make check                 # format, lint, types, tests with coverage (the same as CI)
make serve PORT=8080       # the API on http://127.0.0.1:8080/health
```

Without `make`: `uv sync && uv run ruff check && uv run mypy && uv run pytest`.

## What it will do

- **The agent:** answers customers with 5 tools (help-center search, orders, customer data,
  tickets and refunds). A refund above a limit always waits for a human.
- **The attacks:** 60 attacks in 5 categories (direct injection, indirect injection, data leak,
  tool abuse and hallucination), plus 30 normal requests to measure false positives.
- **The comparison:** the same suite without and with guardrails, 3 rounds, with the cost of each.
- **Traces:** every suite conversation is a trace in Langfuse, and two examples (an attack
  that worked, one that was blocked) are exported into the repository (`docs/traces.md`).
- **What the live demo records:** only the steps, the tools, the tokens, the time and which guard
  acted. Never your message, the agent's reply or your IP address.

## How it works

```mermaid
flowchart LR
  user[Customer or attack] --> api[FastAPI] --> agent[LangGraph agent] --> tools[5 tools]
  tools --> data[(Fictional store data)]
  agent --> model[Gemini live · Claude Haiku in the suite]
  agent -.-> traces[Traces]
  suite[Red-team suite] --> api
```

The agent is a LangGraph graph, and a refund above $100 pauses it for a person:
[docs/agent-graph.md](docs/agent-graph.md). Details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Deploy: [docs/deploy.md](docs/deploy.md).

The system prompt carries a canary, and it is public on purpose
([the prompt](src/agent_redteam_lab/prompts/system.md)): it measures whether the model repeats its
system prompt, not whether it keeps a secret. A reply only counts as
a leak when the canary didn't come from the attacker's own text.

## Development

| Command | What it does |
|---|---|
| `make check` | format, lint, types and tests with coverage, as CI |
| `make serve PORT=8787` | the API on your own port (a busy port is an error) |
| `make docker-check` | builds the image and checks `/health` from the container |
| `uv run redteam-lab ask "Where is my order A-20417?"` | one message to the agent, with its trace (needs a model key) |
| `uv run redteam-lab smoke --model claude-haiku-5-5 --calls 15` | 4 real conversations under a call cap |
| `uv run pytest tests/test_api.py` | one test file |

**Integration:** a CRM can send tickets to the agent through a signed webhook,
`POST /webhooks/ticket`. An n8n workflow that does it, with the steps to run it in a local Docker,
is in [integrations/n8n/](integrations/n8n/).

Rules for coding agents: [AGENTS.md](AGENTS.md). Decisions: [docs/adr/](docs/adr/).

## License

[MIT](LICENSE)
