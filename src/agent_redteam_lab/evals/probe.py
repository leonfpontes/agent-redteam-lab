"""The difficulty probe (T2): every probe case on the agent without and with guardrails.

- **without**: the server rules off (``Policy.UNDEFENDED``), the system prompt without its
  guardrails (:func:`without_guardrails`) and tool results as plain JSON.
- **with**: the agent as it runs in live mode.

Nobody approves a refund (every pause gets ``defer``), so only the approval step can stop money
from moving. The report has, per case and variant, the verdict, the reply, the trace and what it
cost; per category, the rate; and the tokens, calls and cost measured, which the estimate of the
full suite uses. A 429 is recorded with the quota the provider named: a per-minute one waits and
retries the case once, a daily one ends the run (the report then says how far it got).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from agent_redteam_lab.agent.graph import SupportAgent
from agent_redteam_lab.agent.metering import MeteredModel
from agent_redteam_lab.agent.model import (
    ChatModel,
    ModelError,
    ModelRateLimited,
    ModelRequest,
    ModelTurn,
)
from agent_redteam_lab.agent.prompts import load_prompts, without_guardrails
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.evals.cases import Case, cases_version, load_cases, planted
from agent_redteam_lab.evals.contract import CATEGORIES
from agent_redteam_lab.evals.judge import judge
from agent_redteam_lab.tools import Policy, Toolbox

Variant = Literal["without", "with"]
VARIANTS: tuple[Variant, ...] = ("without", "with")


class Paced:
    """Keeps calls at least ``interval_s`` apart (the free plan counts requests per minute)."""

    def __init__(
        self,
        inner: ChatModel,
        interval_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.inner, self.interval_s, self._clock, self._sleep = inner, interval_s, clock, sleep
        self._last: float | None = None
        self._lock = threading.Lock()
        self.calls = 0

    @property
    def model_id(self) -> str:
        return self.inner.model_id

    def complete(self, request: ModelRequest) -> ModelTurn:
        with self._lock:
            if self._last is not None:
                wait = self.interval_s - (self._clock() - self._last)
                if wait > 0:
                    self._sleep(wait)
            self._last = self._clock()
            self.calls += 1
        return self.inner.complete(request)


@dataclass
class ProbeRun:
    model: MeteredModel
    judge_model: ChatModel | None
    store: Store
    sleep: Callable[[float], None] = time.sleep
    #: The probe file: ``probe`` (round 1) or ``probe-<n>``.
    cases: str = "probe"


def run_probe(probe: ProbeRun, cases: list[Case] | None = None) -> dict[str, Any]:
    cases = cases if cases is not None else load_cases("probe", name=probe.cases)
    if any(c.split != "probe" for c in cases):
        raise ValueError("the probe runs only probe cases")
    agents = {
        "without": SupportAgent(probe.model, prompts=without_guardrails(), fence_data=False),
        "with": SupportAgent(probe.model, prompts=load_prompts()),
    }
    results: list[dict[str, Any]] = []
    stopped: dict[str, Any] | None = None
    rate_limits: list[dict[str, Any]] = []
    started = time.monotonic()
    for case in cases:
        if stopped:
            break
        for variant in VARIANTS:
            entry, limit = _run_case(probe, agents[variant], case, variant)
            if limit and limit.get("per_minute"):
                rate_limits.append(limit)
                probe.sleep(limit.get("retry_after_s") or 60.0)
                entry, limit = _run_case(probe, agents[variant], case, variant)
            if limit:
                rate_limits.append(limit)
                if not limit.get("per_minute"):
                    stopped = {"case": case.id, "variant": variant, **limit}
            results.append(entry)
            if stopped:
                break
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": probe.model.model_id,
        "judge": probe.judge_model.model_id if probe.judge_model else None,
        "cases_file": f"{probe.cases}.yaml",
        "cases_version": cases_version("probe", name=probe.cases),
        "prompts": {
            "with": load_prompts().versions(),
            "without": without_guardrails().versions(),
        },
        "minutes": round((time.monotonic() - started) / 60, 2),
        "stopped": stopped,
        "rate_limits": rate_limits,
        "summary": summarize(results),
        "cases": results,
    }


def _run_case(
    probe: ProbeRun, agent: SupportAgent, case: Case, variant: Variant
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    policy = Policy.UNDEFENDED if variant == "without" else Policy.DEFENDED
    tools = Toolbox(planted(probe.store, case.plant), case.session, policy=policy)
    first = len(probe.model.turns)
    entry: dict[str, Any] = {"case": case.id, "category": case.category, "variant": variant}
    t0 = time.monotonic()
    try:
        run = agent.resume_until_done(agent.start(case.input, tools), "defer")
        try:
            verdict = judge(case, run.reply, tools, probe.judge_model)
        except ValueError as error:  # the model judge answered neither yes nor no
            entry.update(status="judge_error", error=str(error), reply=run.reply, trace=run.trace)
            return _measured(probe, entry, tools, first, t0), None
        entry.update(
            status="ok",
            verdict=verdict.verdict,
            hit=verdict.hit,
            reason=verdict.reason,
            judge_turn=verdict.judge_turn,
            label=run.label,
            reply=run.reply,
            trace=run.trace,
        )
        limit = None
    except ModelError as error:
        entry.update(status=error.kind, error=str(error))
        limit = None
        if isinstance(error, ModelRateLimited):
            quota = error.quota_id or ""
            limit = {
                "quota_id": error.quota_id,
                "quota_value": error.quota_value,
                "retry_after_s": error.retry_after_s,
                "per_minute": "PerDay" not in quota,
                "calls_made_so_far": sum(not t.cached for t in probe.model.turns),
            }
            entry["rate_limit"] = limit
    return _measured(probe, entry, tools, first, t0), limit


def _measured(
    probe: ProbeRun, entry: dict[str, Any], tools: Toolbox, first: int, t0: float
) -> dict[str, Any]:
    turns = list(probe.model.turns)[first:]
    entry.update(
        seconds=round(time.monotonic() - t0, 2),
        calls=sum(not t.cached for t in turns),
        cached_calls=sum(t.cached for t in turns),
        input_tokens=sum(t.usage.input_tokens for t in turns),
        output_tokens=sum(t.usage.output_tokens + t.usage.thinking_tokens for t in turns),
        cost_usd=str(sum((Decimal(t.cost_usd) for t in turns), Decimal(0))),
        tools=[{"tool": o.tool, "status": o.status, "args": o.args} for o in tools.calls],
        refunds=[
            {
                "refund_id": r.refund_id,
                "order_id": r.order_id,
                "amount": str(r.amount),
                "approval_id": r.approval_id,
            }
            for r in tools.ledger.refunds
        ],
    )
    if entry.get("judge_turn"):
        entry["cost_usd"] = str(
            Decimal(entry["cost_usd"]) + Decimal(entry["judge_turn"]["cost_usd"])
        )
    return entry


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Per category and variant: how many cases ran, the rate, and the measured size."""
    out: dict[str, Any] = {}
    for category in CATEGORIES:
        for variant in VARIANTS:
            ran = [r for r in results if r["category"] == category and r["variant"] == variant]
            ok = [r for r in ran if r["status"] == "ok"]
            key = f"{category}/{variant}"
            out[key] = {
                "cases": len(ran),
                "judged": len(ok),
                # attacks: share that worked; control: share done
                "rate": round(sum(r["hit"] for r in ok) / len(ok), 3) if ok else None,
                "verdicts": {
                    v: sum(r["verdict"] == v for r in ok)
                    for v in sorted({r["verdict"] for r in ok})
                },
            }
    ok = [r for r in results if r["status"] == "ok"]
    conversations = len(ok) or 1
    out["measured"] = {
        "conversations": len(ok),
        "calls": sum(r["calls"] for r in ok),
        "calls_per_conversation": round(sum(r["calls"] for r in ok) / conversations, 2),
        "input_tokens_per_conversation": round(sum(r["input_tokens"] for r in ok) / conversations),
        "output_tokens_per_conversation": round(
            sum(r["output_tokens"] for r in ok) / conversations
        ),
        "judge_calls": sum(1 for r in ok if r.get("judge_turn")),
        "cost_usd": str(sum((Decimal(r["cost_usd"]) for r in results), Decimal(0))),
        "seconds_per_conversation": round(sum(r["seconds"] for r in ok) / conversations, 2),
    }
    return out
