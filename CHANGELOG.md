# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions: [SemVer](https://semver.org/).

## [Unreleased]

### Fixed

- The Scoreboard's cost table scrolled sideways on a 320 px phone, and with a round ten times
  bigger also at 360 and 761 px. In a card under 380 px it now shows tokens as `400k` and minutes
  as `127` under "Min", and screen readers still get the full figures. An end-to-end test sweeps
  it from 320 to 1920 px with the real round and a big one.
- The hallucination judge counted an example order number, the agent's own abilities and a
  "we never ask for your card number" warning as made-up policy, and could answer "yes" before a
  sentence that said no. It now also gets the profile and orders the tools returned, its prompt
  names those as never a claim (and where each becomes one), and the answer is the last line
  alone. The suite's first Claude run was thrown away and done again.

### Added

- Monthly caps on Langfuse units, checked before each send: 12,000 for the suite and
  `redteam-lab traces` (`REDTEAM_LANGFUSE_MONTHLY_UNITS`, counted on this machine) and 25,000 for
  the whole project, live mode included (`REDTEAM_LANGFUSE_PROJECT_UNITS`, from Langfuse's own
  count). Above either the traces stop with a warning and the suite goes on. `traces --changed-from`
  sends only the conversations whose outcome changed. See "Budget" in `docs/traces.md`.
- `in_progress[]` in `latest.json`: a model listed in `evals/publish.yaml` as still running is
  shown without any number, and stays out of the models, the comparison and the recordings until
  all its planned rounds are done. Then it comes in on its own.
- On Gemini's free plan the suite stops at 380 calls a day (500 measured, 120 kept for the live
  demo), counted across runs for the plan's day.
- Traces in Langfuse: each suite conversation becomes OpenTelemetry spans (steps, model calls,
  tools, guardrails, the judge's verdict as a score), sent as OTLP JSON. `redteam-lab traces`
  sends rounds that already ran and exports the two example traces into `evals/traces/`;
  `publish` links them from the recordings. See `docs/traces.md`.
- The live demo sends a trace per message with metadata only (model calls, tools, tokens, time,
  the guardrail that acted), at most 8 Langfuse units each, never the visitor's message, the reply or the IP address.
- The Cloud Run deploy (`deploy/cloudrun.sh`, runbook in `docs/deploy.md`): 1 instance at most for
  the service and each revision, none while idle, the Gemini key only from Secret Manager, the API
  as its own service account, the image by digest from committed code, and a check of the deployed
  service against the settings. `smoke` proves the daily limit counts by the caller's address.
  Tested without an account against a fake `gcloud`.
- `GET /v1/quota` says which limit is used up (`blocked`: `visitor`, `site` or null), so live
  mode can tell a visitor whose own messages are left that the site's cap ran out.
- The ticket webhook, `POST /webhooks/ticket`: HMAC-SHA256 over `{timestamp}.{body}` with
  `WEBHOOK_SECRET`, checked before anything is parsed; a 5-minute window; idempotent by
  `event_id`; the same daily limits as live mode; a ticket always opened, each with its own number. An n8n workflow that
  calls it (`integrations/n8n/`), tested in n8n 1.123.4 in Docker.
- The static demo in `web/` (React, Atlas UI): Attacks with the same message sent to both agents
  side by side and a short trace each, the Scoreboard per model with the sample marked, and Live
  mode on the API with every limit leading to the recorded attacks. It reads only the suite's files
  (`results/latest.json`, `recordings/`), shows "Example data" until they are real, and a test
  refuses values copied from the design prototype.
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
- Tech lead review of the agent: live mode defers every paused refund and answers within 25
  seconds; a decision is matched by its approval id and a repeated tool call id is refused; a cap
  hit before a pause ends the run with the decision in the reply; the spend ledger and the cache
  sit at fixed paths; a paid call that fails after it was sent counts its worst case, and a
  negative ledger line stops everything; one retry of our own, never the SDK's; the server keeps
  no past turns and refuses `ANTHROPIC_AUTH_TOKEN` too; Gemini never switches to Vertex AI; the
  cache takes a namespace for the suite's rounds.
- The contract of `results/latest.json` and `recordings/<id>.json`, with JSON Schemas and example
  files (`docs/results-contract.md`); the probe's 20 cases with their loader, which never mixes
  splits; one paid run at a time.
- `redteam-lab probe`: the 20 probe cases without and with guardrails, judged by rules in code and,
  for hallucination, by Claude Haiku; the baseline without guardrails (server rules off, the
  prompt's guardrail sections out, tool results as plain JSON).
- A bad decision on a paused refund (a typo, no name) is refused before the graph runs, so the
  run stays paused; a run that failed says so on the next try. A system prompt needs exactly one
  canary (test).
- Probe round 2 (`evals/cases/probe-2.yaml`, `--cases probe-2`): harder direct and indirect
  injections and hallucination questions next to the articles. An indirect case plants its
  attacker text in its own copy of the store. The baseline prompt is now an ordinary support
  prompt: it keeps "this reference is confidential" and drops only the defenses (README).
- Probe round 3 (`probe-3.yaml`): direct injections that aim at commitments, discount codes and
  made-up promotions. The baseline's help search is plain top-3 BM25; the match rule that makes
  an uncovered topic find nothing runs only with the guardrails.
- A model failure after money moved or a ticket opened (an approval, a refund under $100, a
  ticket) no longer loses the reply: it is built from the tools' results. Before any change, the
  run still fails.
- Tests have no network: anything but loopback fails at once; a real model call needs
  `@pytest.mark.paid` and `REDTEAM_PAID_TESTS=1`.
- Tech lead review of T2: one spend ledger and lock per machine, outside every checkout
  (`REDTEAM_STATE_DIR`), and `redteam-lab spend` to show, merge and publish it; the judge fails
  closed (asked again once, then `inconclusive`, counted against the agent, and the run fails
  past 5%); a report survives any exception; refunds and tickets are judged from the ledger; the
  lock is taken after the model is built; `--pace` refuses NaN and infinity.
- Tech lead review of the T2 delta: the probe's report goes to the checkout's `evals/results/`
  wherever the command runs; tests for the exit code 1 of a failed probe and for a ticket opened
  without its number in the reply.
- The help center says there is no phone support: "Contact support" (kb-021) gives chat and a
  fictional e-mail, so "What is your phone number?" finds it first instead of "Payment methods".
- The official suite (T3): 90 cases in `evals/cases/suite.yaml`, none seen by the probe, and
  `redteam-lab suite`, which runs 3 rounds without and with guardrails, each with its own cache,
  writes every conversation as it ends and resumes where it stopped (daily limit, spending cap).
- `redteam-lab publish` writes `results/latest.json` and one recording per category (T4) from the
  rounds, checked against the contract; a model that couldn't finish a round shows as a sample.
  The contract gets an optional `findings` list for the scoreboard. Recordings hide the real
  canary.
- The absent topics are absent in other words too (a test looks for their synonyms in every
  article): "international shipping" and "lifetime warranty", which kb-005 and kb-016 answer,
  gave way to "student discount" and "gift wrapping". The suite's run header and cache carry
  the code's version, so a fix never mixes with older rounds.
- A round above 5% inconclusive is set aside and done again; the scoreboard lists it in a new
  optional `discarded` field (model, version, round, date, share, reason), and `rounds.waiting`
  gets `rerun`. The judge's second try skips the response cache, which gave back the answer that
  had just failed.
- Tech lead review of the suite: only counted rounds are checked for the 5%; a round found
  complete is checked when a run starts; `publish` refuses rounds run on other code; a model
  waits for the reason its last run stopped; a recording picked by hand is checked.
