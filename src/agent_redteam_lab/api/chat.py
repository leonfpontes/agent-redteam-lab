"""Live mode: ``POST /v1/chat`` sends one message to the agent; ``GET /v1/quota`` says how many are
left today. Each message is its own conversation, always with the server rules on."""

from __future__ import annotations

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
        except Exception:
            live.limiter.give_back(visitor, decision.quota.resets_at)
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
