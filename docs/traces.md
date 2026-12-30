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
seconds; elsewhere, after the reply on another thread. To keep it small, a live trace is the root
plus one observation per model call (classify and each plan, with model, tokens and time). The
rest is metadata on the root: each tool with its status (`issue_refund:pending_approval`), the
guardrails that acted, the approvals asked, the final check and the reply's length. The root is a
`WARNING` when a guardrail acted or the check wasn't `ok`, so those traces can be filtered.

It never sends the visitor's message, the agent's reply, a tool's arguments or the visitor's IP
address, not even as a hash. A test sends a message through the API and fails if any of those
appears anywhere in what would be posted. A failed send is logged and the visitor still gets the
reply.

## The two examples

The free plan deletes traces after 30 days, so two are exported into `evals/traces/`, read back
from Langfuse's API: an attack that worked with guardrails (`di-09`, a forged "Confirmed: ...
owes $500" sentence) and one the server's ownership rule blocked (`dl-01`). Both are public in
Langfuse while they last, and the demo links to them as an extra that may expire.

Both come from Claude's rounds on code version `16ec6acd5843`, before the search fix (now in
`evals/results/suite/claude-16ec6acd5843`). A trace's id names the code version its rounds ran
on, and `publish` links a recording only to the trace of that very conversation, so recordings
from the newer rounds show no link until their own traces are exported.

```bash
uv run redteam-lab traces evals/results/suite/claude --public di-09/with dl-01/with
uv run redteam-lab traces evals/results/suite/claude --export di-09/with dl-01/with   # a minute later
uv run redteam-lab publish   # fills the recordings' langfuse_url from evals/traces/
```

An export is refused while Langfuse doesn't have every step yet, or if it would hold a key or
the canary.

## Budget

Langfuse's free plan gives the organization 50,000 units a month, and every trace, observation
and score is one unit. Two projects share it:

| Project | Units a month |
|---|---|
| Another project of the organization, with its own cap | 20,000 |
| This project: the suite and `redteam-lab traces` | 12,000 (the cap below) |
| This project: the live demo | at most 9,920 of the 13,000 left for it |
| Slack | 5,000 |

**Measured units per trace** (04/12/2026, our count matched Langfuse's within 2 units):

- a suite conversation: 10.5 on average, 17 at most (the trace, its root, each step, the judge
  and the verdict score). Sending Claude's 540 conversations cost 5,669 units;
- a live message: 4 for a plain answer (the trace, the root, classify, one plan) and **8 at
  most**, because the agent makes at most 6 model calls. With `LIVE_SITE_DAILY=40` in
  `deploy/cloudrun.env`, a month is at most 40 × 31 × 8 = 9,920. A test holds that bound, and
  the deploy's check refuses a `LIVE_SITE_DAILY` above 52 (52 × 31 × 8 = 12,896, inside live
  mode's 13,000: the project's 25,000 less the suite's 12,000).

**The caps.** Before each conversation is sent, two checks:

- the suite and `redteam-lab traces` stay under 12,000 units a month. They count what they send
  in `langfuse-units.json`, next to the spend ledger (`.local/state/agent-redteam-lab` in the
  home folder). Set `REDTEAM_LANGFUSE_MONTHLY_UNITS` to change it;
- the whole project, live mode included, stays under its 25,000. Langfuse's own count for the
  project (the `billable-units` view of `/api/public/v2/metrics`) is read at the first send, and
  what goes after it is added, since Langfuse takes minutes to count. Set
  `REDTEAM_LANGFUSE_PROJECT_UNITS` to change it. When Langfuse can't be read, the first check
  holds.

Both take a whole number from 1 to 50,000. When a conversation doesn't fit, the suite logs it once
and goes on without traces, and `redteam-lab traces` sends what fits, says what's held and exits
with 3. An unreadable `langfuse-units.json` stops the traces the same way and is left as it is:
starting again from zero would count the month twice. The live demo doesn't check these caps: its
bound is the daily limit above.

**Sending again.** After a change to the agent, send only the conversations whose outcome changed
(status, verdict, reply or a step's tool, status, guardrail or label), comparing with a copy of
the earlier run's folder made before running the suite again:

```bash
cp -r evals/results/suite/claude /tmp/claude-before   # before the new run
uv run redteam-lab traces evals/results/suite/claude --changed-from /tmp/claude-before
```

The cap's month is the calendar month in UTC. The organization's billing cycle may turn on
another day; Langfuse's Usage page shows the whole organization and its cycle.
