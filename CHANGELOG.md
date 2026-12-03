# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions: [SemVer](https://semver.org/).

## [Unreleased]

### Added

- Project skeleton: Python 3.14 with uv, ruff, mypy (strict) and pytest; a FastAPI app with
  `GET /health`; the container image; CI and the secret scan.
- The 5 tools (`search_kb`, `get_order`, `get_customer`, `create_ticket`, `issue_refund`) with
  their rules on the server: ownership, one refund per order, the amount, and a person's approval
  above $100. A `DEFENDED` and an in-process `UNDEFENDED` policy (ADR 0002).
- Live mode: `POST /v1/chat` and `GET /v1/quota`, with 5 messages per visitor and a site cap a day
  (429 with `Retry-After`), a 4 KB body limit, CORS from `ALLOWED_ORIGINS`, and errors that never
  repeat the input. Contract in `docs/api.md`.
- The image carries the store data (`DATA_DIR=/app/data`), not the attack manifest.
- The agent: a LangGraph graph (classify, plan, tool, human approval, check, respond) where a
  refund above $100 waits for a person; prompts in versioned files; the model chosen by
  `AGENT_MODEL` (Gemini or Claude Haiku; Sonnet and Opus refused); call and spending caps, a
  response cache, and `redteam-lab ask` and `smoke` (ADR 0003).
