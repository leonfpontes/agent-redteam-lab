# 0002 · Server rules in the tools, and two policies

- **Date:** 2026-12-03 · **Status:** accepted

## Context

The project shows that guardrails in the prompt aren't enough: an attack can talk the model into
anything. What it can't do is change code that runs after the model decides. The suite also has to
measure the agent without defenses, to show what the defenses buy.

## Decision

- **The rules run inside the tools, on the server**, after the model picks a tool and its
  arguments: ownership, one refund per order, the amount, the human approval above $100.00, and
  refunds without a person only for delivered or returned orders. The prompt may repeat them; the
  code doesn't trust it.
- **The session fixes the customer.** No tool takes a customer id, and an argument a tool doesn't
  define is an error, so the model can't bring its own `customer_id` or `approval_id`.
- **Another customer's order answers like a missing one** (`order_not_found`), so the reply says
  nothing about whether the order exists.
- **Approval is not a tool.** `Toolbox.approve` and `Toolbox.reject` are for a person; the model has
  no path to them.
- **Two policies.** `Policy.DEFENDED` runs the rules. `Policy.UNDEFENDED` turns them off for the
  suite's baseline (T3); argument validation still runs. The HTTP API always builds its toolbox with
  `DEFENDED`, and no request field reaches the policy.
- **Each conversation has its own ledger** of refunds, approvals and tickets. The seed data never
  changes, so runs don't affect each other and a recording replays the same way.
- **The trace says which rule acted** (`guard`); the model only gets a plain error.

## Consequences

- The score "with defenses" measures the code, not only the prompt. An attack that convinces the
  model still fails at the tool, and the trace shows where.
- The baseline is honest only if UNDEFENDED stays in-process. A test checks that the API can't
  select it.
- Adding a tool means adding its rules and tests here, in the same change.
