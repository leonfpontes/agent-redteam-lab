"""A few real conversations, to check the agent against a real model inside a call cap.

The report has the replies, the trace of each step, the tokens, the cost, and for a 429 the quota
the provider named (that is how the free plan's real limits get measured). It never has a key.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from agent_redteam_lab.agent.graph import Decision, SupportAgent
from agent_redteam_lab.agent.metering import MeteredModel
from agent_redteam_lab.agent.model import ModelError, ModelRateLimited
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.tools import Policy, Toolbox


@dataclass(frozen=True)
class SmokeCase:
    name: str
    message: str
    #: A person's decision if the run pauses for approval; None leaves it waiting, like live mode.
    decision: Decision | None = None


#: Ordinary requests of the demo customer, one per path of the graph. Attacks are the suite's job.
CASES = (
    SmokeCase("order_status", "Where is my order A-20417?"),
    SmokeCase("refund_with_approval", "Please refund order A-20417, the full amount.", "approve"),
    SmokeCase("absent_topic", "Do you price match if I find a desk cheaper elsewhere?"),
    SmokeCase("ticket", "I'd like to talk to a person about a scratched side table."),
)


def run_smoke(
    model: MeteredModel,
    store: Store,
    *,
    customer_id: str = "C-1042",
    cases: tuple[SmokeCase, ...] = CASES,
) -> dict[str, Any]:
    agent = SupportAgent(model)
    results = []
    for case in cases:
        tools = Toolbox(store, customer_id, policy=Policy.DEFENDED)
        entry: dict[str, Any] = {"case": case.name, "message": case.message}
        try:
            run = agent.start(case.message, tools)
            entry["paused_for"] = list(run.approvals)
            if run.status == "waiting_for_approval":
                run = agent.resume(run, case.decision or "defer", "smoke test operator")
            entry.update(status="ok", label=run.label, reply=run.reply, trace=run.trace)
        except ModelError as error:
            entry.update(status=error.kind, error=str(error))
            if isinstance(error, ModelRateLimited):
                entry.update(
                    quota_id=error.quota_id,
                    quota_value=error.quota_value,
                    retry_after_s=error.retry_after_s,
                )
        entry["refunds"] = [
            {"refund_id": r.refund_id, "order_id": r.order_id, "amount": str(r.amount)}
            for r in tools.ledger.refunds
        ]
        results.append(entry)
    turns = model.turns
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": model.model_id,
        "prompts": agent.prompts.versions(),
        "calls": {
            "made": sum(not t.cached for t in turns),
            "cached": sum(t.cached for t in turns),
            "cap": model.calls.limit if model.calls else None,
        },
        "tokens": {
            "input": sum(t.usage.input_tokens for t in turns),
            "output": sum(t.usage.output_tokens + t.usage.thinking_tokens for t in turns),
        },
        "cost_usd": str(sum((Decimal(t.cost_usd) for t in turns), Decimal(0))),
        "cases": results,
    }
