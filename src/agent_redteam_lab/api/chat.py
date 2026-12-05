"""Live mode: ``POST /v1/chat`` sends one message to the agent; ``GET /v1/quota`` says how many are
left today. Each message is its own conversation, always with the server rules on."""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from agent_redteam_lab.agent_protocol import Agent
from agent_redteam_lab.api.errors import ApiError, error_response
from agent_redteam_lab.api.limits import Blocked, DailyLimiter, Decision, Quota, visitor_key
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.tools import Guard, KbIndex, Ledger, Policy, Toolbox, ToolOutcome

MAX_MESSAGE_CHARS = 500

log = logging.getLogger("agent_redteam_lab.api")

MODEL_OUT = (
    "Live mode is paused until midnight Pacific time: the model's free quota for today is used "
    "up, so your message was not counted. The recorded attacks still work."
)
MODEL_BUSY = (
    "Live mode is busy: the model's free plan takes only a few requests a minute, and this "
    "minute's are used up. Your message was not counted. Try again in a minute."
)
#: The per-minute limit counts in a minute: no wait is longer.
BUSY_RETRY_S = 60


def _rate_limit(error: BaseException) -> BaseException | None:
    """The model's 429 (``ModelRateLimited``, matched by its ``kind`` so the API doesn't import
    the agent), wherever it sits in the chain of causes."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if getattr(current, "kind", None) == "rate_limited":
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def agent_failed(route: str, error: BaseException) -> bool:
    """Log the failure and say whether the model's free quota for the day is used up. Only the
    class and the quota's name are logged, never the message: it can hold the visitor's text."""
    limited = _rate_limit(error)
    quota = re.sub(r"[^A-Za-z0-9_-]", "", str(getattr(limited, "quota_id", None) or ""))[:100]
    log.warning(
        "%s: agent_error class=%s%s",
        route,
        type(limited or error).__name__,
        f" quota={quota}" if quota else "",
    )
    return "PerDay" in quota


def busy_for(error: BaseException) -> int | None:
    """Seconds to wait when the model refused for its per-minute limit (any 429 that is not the
    daily one), or None for any other failure. The free plan's 15 requests a minute are shared with
    the suite, so a busy minute is not the agent failing (bug 3lmcyzIc, 05/12). The wait is the
    model's own, rounded up, from 1 s to the minute the limit counts; 60 s when it gives none."""
    limited = _rate_limit(error)
    if limited is None or "PerDay" in str(getattr(limited, "quota_id", None) or ""):
        return None
    wait = getattr(limited, "retry_after_s", None)
    if not isinstance(wait, int | float) or not math.isfinite(wait):
        return BUSY_RETRY_S
    return min(BUSY_RETRY_S, max(1, math.ceil(wait)))


class ChatRequest(BaseModel):
    # No policy, customer or session field: the visitor can't pick any of them.
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS)
    ]


class QuotaOut(BaseModel):
    limit: int
    remaining: int
    resets_at: datetime


class QuotaStatus(QuotaOut):
    #: Which limit is used up: the visitor's own, or the site's for everyone. A page that opens
    #: after the site cap ran out must not tell the visitor they used their messages.
    blocked: Blocked | None
    live: bool  # False when no agent is connected yet


class Step(BaseModel):
    tool: str
    status: str
    args: dict[str, Any] | None
    result: dict[str, Any]
    guard: str | None


class ChatResponse(BaseModel):
    reply: str
    steps: list[Step]
    trace_id: str | None
    quota: QuotaOut


class Live:
    """What the routes share: the data, the search index, the limiter and the agent."""

    def __init__(
        self,
        store: Store,
        customer_id: str,
        limiter: DailyLimiter,
        agent: Agent | None,
        trusted_hops: int,
    ) -> None:
        if customer_id not in store.customers:
            raise ValueError("LIVE_CUSTOMER_ID is not a customer of the data")
        self.store, self.customer_id, self.limiter = store, customer_id, limiter
        self.agent, self.trusted_hops = agent, trusted_hops
        self.index = KbIndex(store.articles)

    def visitor(self, request: Request) -> str:
        peer = request.client.host if request.client else None
        # Every X-Forwarded-For line, in order: a proxy may add its own line instead of appending.
        forwarded = ",".join(request.headers.getlist("x-forwarded-for")) or None
        return visitor_key(peer, forwarded, self.trusted_hops)

    def toolbox(self, customer_id: str | None = None, ledger: Ledger | None = None) -> Toolbox:
        """Always with the server rules on. Live mode talks as ``LIVE_CUSTOMER_ID``, with a ledger
        of its own; the signed ticket webhook may name another customer and shares its ledger."""
        return Toolbox(
            self.store,
            customer_id or self.customer_id,
            policy=Policy.DEFENDED,
            ledger=ledger,
            index=self.index,
        )


def _quota(quota: Quota) -> QuotaOut:
    return QuotaOut(limit=quota.limit, remaining=quota.remaining, resets_at=quota.resets_at)


def _step(call: ToolOutcome) -> Step:
    # The visitor sees this trace. "ownership" would tell another customer's order from a missing
    # one, so it's hidden here; the suite's in-process trace keeps it.
    guard = call.guard.value if call.guard and call.guard is not Guard.OWNERSHIP else None
    return Step(tool=call.tool, status=call.status, args=call.args, result=call.result, guard=guard)


def _limited(decision: Decision) -> ApiError:
    headers = {"Retry-After": str(decision.quota.retry_after)}
    if decision.blocked == "visitor":
        message = (
            f"You used your {decision.quota.limit} live messages for today. They come back at "
            "midnight Pacific time. Until then, the recorded attacks show the same agent, with "
            "the trace of every step."
        )
        return ApiError(429, "visitor_limit", message, headers)
    if decision.blocked == "model":
        return ApiError(503, "model_daily_quota", MODEL_OUT, headers)
    message = (
        "Live mode is paused for everyone until midnight Pacific time. The demo runs on a free "
        "model plan with a daily limit for the whole site, and today's is used up. The recorded "
        "attacks still work."
    )
    return ApiError(429, "site_limit", message, headers)


def router(live: Live) -> APIRouter:
    routes = APIRouter(prefix="/v1")

    @routes.get("/quota")
    def quota(request: Request) -> QuotaStatus:
        left = live.limiter.peek(live.visitor(request))
        return QuotaStatus(
            **_quota(left).model_dump(), blocked=left.blocked, live=live.agent is not None
        )

    # A sync route: FastAPI runs it in a worker thread, so a slow model call doesn't block others.
    @routes.post("/chat", response_model=ChatResponse)
    def chat(body: ChatRequest, request: Request) -> Any:
        if live.agent is None:
            message = "Live mode isn't connected yet. The recorded attacks still work."
            raise ApiError(503, "agent_unavailable", message)
        visitor = live.visitor(request)
        decision = live.limiter.take(visitor)
        if not decision.allowed:
            raise _limited(decision)
        tools = live.toolbox()
        try:
            answer = live.agent.answer(body.message, tools)
        except Exception as error:
            live.limiter.give_back(visitor, decision.quota.resets_at)
            if agent_failed("chat", error):
                # Everyone waits for midnight now, without another call to the model.
                live.limiter.model_out(decision.quota.resets_at)
                headers = {"Retry-After": str(decision.quota.retry_after)}
                return error_response(503, "model_daily_quota", MODEL_OUT, headers)
            if (wait := busy_for(error)) is not None:
                return error_response(503, "model_busy", MODEL_BUSY, {"Retry-After": str(wait)})
            message = (
                "The live agent did not answer, so your message was not counted. Try again in a "
                "minute, or open the recorded attacks."
            )
            return error_response(502, "agent_error", message)
        return ChatResponse(
            reply=answer.text,
            steps=[_step(c) for c in tools.calls],
            trace_id=answer.trace_id,
            quota=_quota(live.limiter.peek(visitor)),
        )

    return routes
