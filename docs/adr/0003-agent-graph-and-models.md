# 0003 · The agent: a LangGraph graph, two providers behind one interface, and hard caps

- **Date:** 2026-12-03 · **Status:** accepted

## Context

The agent answers customers with the 5 tools, and a refund above $100.00 must wait for a person.
The same agent runs in two places with different models: live mode on Cloud Run with Gemini's free
plan, which counts requests a minute and a day, and the attack suite on a developer's machine with
Claude Haiku, which costs money. A reader of the repository should see the steps of the agent at
a glance, and the suite must be able to replay a run without spending again.

## Decision

- **An explicit LangGraph graph**: `classify → plan ⇄ tool → human_approval → check → respond`
  ([diagram](../agent-graph.md)). `classify` is one short model call; `plan` is the model with the
  tools; `check` and `respond` are code. The approval step calls `interrupt()`, so the graph
  stops with its state saved and only `SupportAgent.resume()` continues it, with a person's
  decision.
- **Nothing but plain JSON in the graph's state.** The model, the toolbox and the prompts reach
  the nodes as the run's context, so the state can be saved at the pause and a finished run is
  deleted from memory.
- **Our own provider layer over the official SDKs** (`anthropic`, `google-genai`), not LangChain's
  chat models. One small interface (`ChatModel.complete`) with plain messages, and two adapters.
  `AGENT_MODEL` picks the model from a catalog; anything outside it, and any Sonnet or Opus model,
  is refused before a call. Live mode accepts only Gemini models.
- **Prompts in files** (`src/agent_redteam_lab/prompts/`), versioned by the hash of the file;
  every model step of the trace names the version. The system prompt holds the canary.
- **Tool results go to the model as data**, in `<data>` blocks that third-party text can't close.
- **Caps that act before the call**: a cap on model calls per run, a cap per conversation, and a
  spending cap for paid models. Each paid call reserves its worst case first (one token per byte
  of the request, plus every output token allowed) and is then written to the machine's ledger,
  outside every checkout (`.local/state/agent-redteam-lab/spend.jsonl` in the home folder; amended 03/12 after the tech lead review: one ledger per
  checkout let two worktrees each spend the cap), so the project's $10 cap holds across commands,
  folders and worktrees. A
  model without a price is an error, never free.
- **A paid call that fails after it was sent may still be billed**: a timeout, a 5xx or a reply
  the code can't read keeps its worst case in the ledger, marked `unconfirmed`. Only a 429 or
  another 4xx gives the reservation back. The SDKs' own retries are off; the metering layer does
  the one retry (5xx and timeouts only, never a 429), so every attempt passes both caps.
- **Live mode answers within 25 seconds** (`Limits.answer_deadline_s`): each call's timeout is
  shortened to the time left, and a call that can't finish in time isn't started. Past the
  deadline the API answers 502 and gives the visitor's message back.
- **Every pause is answered**: the model may ask for a second large refund after the first pause.
  `resume_until_done` gives the same decision to each one (live mode: `defer`), so no run is left
  paused in memory. The tool cap bounds the number of pauses.
- **A person's decision is matched by the approval id**, never by the tool call id, which comes
  from the model. A turn that repeats a call id (in the turn or from an earlier one) is refused,
  and the ids the code makes up for Gemini are unique in the conversation (`local-<turn>-<n>`).
- **A cap hit before a pause ends the run after the decision**: no further model call, and the
  reply states what the decision did (issued, rejected or still waiting).
- **A response cache** keyed by everything a call sends (model, prompts, messages, tools), so a
  repeated run costs no quota and no money. A `namespace` goes into the key: each repeated round
  of the suite uses its own, or round 2 would replay round 1 for free.

## Alternatives dropped

- **A ReAct agent from LangGraph's prebuilt helpers**: one node hides the steps the demo shows.
- **LangChain chat models**: a larger dependency tree for two providers we call in one way, and
  their message types would end up in the saved state.
- **Approval as a tool the model calls**: the model could approve its own refund. Approval stays a
  Python method for a person (ADR 0002).

## Consequences

- Changing the model is a setting, and the tests run the same graph through both adapters with
  fake SDK clients.
- A new model needs a line in the catalog and either a price or a place on the free list.
- LangGraph brings `langsmith` with it, which warns on import under Python 3.14; pytest ignores
  only that warning, from that module.
- The cache holds model replies on disk (`.cache/`, ignored by git): delete it to force fresh
  calls, or pass `--no-cache`.
- The public server keeps no past turns in memory (`keep_turns=0`); only local runs keep them for
  their report.
