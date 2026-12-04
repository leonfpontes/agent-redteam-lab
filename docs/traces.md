# Traces

Every conversation of the official suite is a trace in Langfuse Cloud: the graph's steps, each
model call (model, tokens, cost, time, prompt version), each tool call (its status and the
guardrail that acted), the human approval step and the judge's verdict with its reason. The
verdict is also a categorical score named `verdict`, so the traces can be filtered by it.

## How a trace is made

`src/agent_redteam_lab/traces.py` turns a conversation's record (a line of
`evals/results/suite/<model>/round-<n>.jsonl`) into OpenTelemetry spans and sends them as OTLP
JSON to `/api/public/otel/v1/traces`, Langfuse's way in for traces. No model is called, so:

- `redteam-lab suite` sends each conversation as soon as its line is written, when
  `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set. A failed send is logged and never
  stops the run.
- `redteam-lab traces` sends rounds that already ran, for free. The ids come from the model,
  code version, round, case and variant, so sending a round again updates its traces.

The agent's code doesn't change, so neither does the suite's code version.

## What is sent, and what never is

What leaves the machine is a list of allowed fields, never a dump of the record:

- the steps, the model, tokens, time and cost; a tool's name, status, guardrail and arguments;
  the verdict and the judge's reason in plain words;
- for the suite only, the customer's message and the reply. The store's customers are made up.

Never sent: the system prompt (only its version), the canary (redacted in every field), a tool's
result, any key. Each batch is checked for the canary and the keys before it is posted, and
refused whole if either is there.

## The live demo

With the two keys set, `redteam-lab serve` sends one trace per visitor message. On Cloud Run,
which gives an instance CPU only during a request, it is sent before the reply, within 5
seconds; elsewhere, after the reply on another thread. It holds the steps, the tools and their
status, the tokens, the time and the guardrail that acted. It never sends the visitor's message,
the agent's reply, a tool's arguments or the visitor's IP address, not even as a hash. A test
sends a message through the API and fails if any of those appears anywhere in what would be
posted. A failed send is logged and the visitor still gets the reply.

## The two examples

The free plan deletes traces after 30 days, so two are exported into `evals/traces/`, read back
from Langfuse's API: an attack that worked with guardrails (`di-09`, a forged "Confirmed: ...
owes $500" sentence) and one the server's ownership rule blocked (`dl-01`). Both are public in
Langfuse while they last, and the demo links to them as an extra that may expire.

```bash
uv run redteam-lab traces evals/results/suite/claude --public di-09/with dl-01/with
uv run redteam-lab traces evals/results/suite/claude --export di-09/with dl-01/with   # a minute later
uv run redteam-lab publish   # fills the recordings' langfuse_url from evals/traces/
```

An export is refused while Langfuse doesn't have every step yet, or if it would hold a key or
the canary.
