"""``POST /webhooks/ticket``: a CRM (or the n8n flow in ``integrations/n8n/``) sends a customer's
ticket; the agent answers it and the ticket is opened in the webhook's ledger, in memory, where
every ticket gets its own number (a restart starts the numbers again: this is a demo's desk).

The request is signed with a shared secret (``WEBHOOK_SECRET``), the way Stripe and GitHub sign
theirs:

- ``X-Webhook-Timestamp``: Unix seconds when the request was signed;
- ``X-Webhook-Signature``: ``sha256=`` and the hex HMAC-SHA256 of ``"{timestamp}.{raw body}"``.

The signature is checked on the raw bytes before the body is parsed, so an unsigned request costs
nothing and learns nothing: the answer is the same 401 for a missing, malformed, wrong or stale
signature, and it never repeats the input. A request older or newer than five minutes is refused,
and an ``event_id`` that already came is answered from memory (a CRM's retry never runs the agent
twice). Then the webhook spends from the same daily limits as ``/v1/chat``.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool

from agent_redteam_lab.api.chat import (
    MAX_MESSAGE_CHARS,
    Live,
    QuotaOut,
    Step,
    _limited,
    _quota,
    _step,
    agent_failed,
)
from agent_redteam_lab.api.errors import ApiError, error_response, invalid_fields
from agent_redteam_lab.tools import Ledger

#: How far the signed timestamp may be from the server's clock, in seconds, either way.
TOLERANCE_S = 300
#: Events remembered for idempotency. The daily limits (50 for the site) keep this far above what
#: can arrive inside the tolerance, so a replay inside the window is always found. Memory only: a
#: restart forgets them, so a request captured in the last 5 minutes could run once more.
REMEMBERED_EVENTS = 1000
#: A secret shorter than this is refused when the server starts.
MIN_SECRET_CHARS = 32

SIGNATURE_HEADER = "x-webhook-signature"
TIMESTAMP_HEADER = "x-webhook-timestamp"
_SIGNATURE = re.compile(r"sha256=([0-9a-f]{64})")
_TIMESTAMP = re.compile(r"[0-9]{1,12}")

EventId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
CustomerId = Annotated[str, StringConstraints(pattern=r"^C-[0-9]{4}$")]


class TicketEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: EventId
    #: The store's customer the ticket is about. Empty: the live customer (``LIVE_CUSTOMER_ID``).
    customer_id: CustomerId | None = None
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS)
    ]


class TicketAnswer(BaseModel):
    event_id: str
    ticket_id: str
    reply: str
    steps: list[Step]
    quota: QuotaOut


class WebhookSecretError(ValueError):
    """``WEBHOOK_SECRET`` is set but too short. The message never carries the value."""


def check_secret(secret: str | None) -> str | None:
    """The secret to sign with, or None (the webhook answers 503). Too short is an error, and so is
    a space or a line break at either end: the sender would sign with it and never match."""
    if secret is None or not secret.strip():
        return None
    if secret != secret.strip():
        raise WebhookSecretError(
            "WEBHOOK_SECRET starts or ends with a space or a line break; remove it, and sign with "
            "the same value"
        )
    if len(secret) < MIN_SECRET_CHARS:
        raise WebhookSecretError(
            f"WEBHOOK_SECRET must have at least {MIN_SECRET_CHARS} characters "
            "(for example: python -c 'import secrets; print(secrets.token_hex(32))')"
        )
    return secret


def sign(secret: str, timestamp: int | str, body: bytes) -> str:
    """The ``X-Webhook-Signature`` value for a body. The n8n flow and the tests sign this way."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"sha256={mac.hexdigest()}"


def _unauthorized() -> ApiError:
    # One answer for every signature problem: a caller without the secret learns nothing.
    return ApiError(
        401,
        "invalid_signature",
        "The request is not signed with this server's webhook secret, or the signature is more "
        f"than {TOLERANCE_S // 60} minutes old.",
    )


def verify(
    secret: str, timestamp: str | None, signature: str | None, body: bytes, now: float
) -> None:
    ts = (timestamp or "").strip()
    match = _SIGNATURE.fullmatch((signature or "").strip())
    if not _TIMESTAMP.fullmatch(ts) or match is None:
        raise _unauthorized()
    expected = sign(secret, ts, body).removeprefix("sha256=")
    if not hmac.compare_digest(expected, match.group(1)):
        raise _unauthorized()
    if abs(now - int(ts)) > TOLERANCE_S:
        raise _unauthorized()


class _Events:
    """The answers already given, by ``event_id``, with the hash of the body that got them."""

    def __init__(self, size: int = REMEMBERED_EVENTS) -> None:
        self._seen: OrderedDict[str, tuple[str, dict[str, Any]]] = OrderedDict()
        self._running: set[str] = set()
        self._size = size
        self._lock = threading.Lock()

    def claim(self, event_id: str, digest: str) -> dict[str, Any] | None:
        """The stored answer for a retry of the same event, or None when this request runs it."""
        with self._lock:
            if event_id in self._seen:
                stored_digest, answer = self._seen[event_id]
                if stored_digest != digest:
                    raise ApiError(
                        409,
                        "event_conflict",
                        "This event_id already came with a different body. Send a new event_id.",
                    )
                return answer
            if event_id in self._running:
                raise ApiError(
                    409, "event_in_progress", "This event is still being answered. Retry later."
                )
            self._running.add(event_id)
            return None

    def done(self, event_id: str, digest: str, answer: dict[str, Any] | None) -> None:
        """Keep a successful answer; a failed one is forgotten, so the CRM can retry it."""
        with self._lock:
            self._running.discard(event_id)
            if answer is None:
                return
            self._seen[event_id] = (digest, answer)
            while len(self._seen) > self._size:
                self._seen.popitem(last=False)


def router(live: Live, secret: str | None, clock: Callable[[], float] = time.time) -> APIRouter:
    routes = APIRouter(prefix="/webhooks")
    events = _Events()
    desk = Ledger()  # every event's ticket in one ledger, so no two get the same number

    # Async, to read the raw body before anything parses it; the model call itself runs in a
    # worker thread, like /v1/chat.
    async def ticket(request: Request) -> JSONResponse:
        if secret is None:
            raise ApiError(
                503,
                "webhook_disabled",
                "The ticket webhook is off on this server: it has no WEBHOOK_SECRET.",
            )
        raw = await request.body()
        verify(
            secret,
            request.headers.get(TIMESTAMP_HEADER),
            request.headers.get(SIGNATURE_HEADER),
            raw,
            clock(),
        )
        try:
            event = TicketEvent.model_validate_json(raw)
        except ValidationError as error:
            fields = invalid_fields(
                [{**e, "loc": ("body", *e.get("loc", ()))} for e in error.errors()]
            )
            message = f"Check these fields: {', '.join(fields)}."
            return error_response(422, "invalid_request", message, fields=fields)
        customer_id = event.customer_id or live.customer_id
        if customer_id not in live.store.customers:
            # A signed caller only: it can learn which fictional customers exist, nothing more.
            fields = ["customer_id"]
            return error_response(
                422, "invalid_request", "Check these fields: customer_id.", fields=fields
            )
        digest = hashlib.sha256(raw).hexdigest()
        stored = events.claim(event.event_id, digest)
        if stored is not None:
            return JSONResponse(stored, headers={"X-Webhook-Replayed": "true"})
        answer: dict[str, Any] | None = None
        try:
            answer = await _run(live, desk, request, event, customer_id)
            return JSONResponse(answer)
        finally:
            events.done(event.event_id, digest, answer)

    routes.add_api_route("/ticket", ticket, methods=["POST"], response_model=None)
    return routes


async def _run(
    live: Live, desk: Ledger, request: Request, event: TicketEvent, customer_id: str
) -> dict[str, Any]:
    if live.agent is None:
        raise ApiError(503, "agent_unavailable", "The agent isn't connected on this server yet.")
    visitor = live.visitor(request)
    decision = live.limiter.take(visitor)
    if not decision.allowed:
        raise _limited(decision)
    tools = live.toolbox(customer_id, ledger=desk)
    agent = live.agent
    try:
        reply = await run_in_threadpool(lambda: agent.answer(event.message, tools))
        ticket_id = _opened_ticket(tools.calls)
        if ticket_id is None:
            # The agent didn't open one itself: the server always does, with the CRM's subject.
            opened = tools.call("create_ticket", {"topic": event.subject})
            if opened.status != "ok":
                raise RuntimeError("the server could not open the ticket")
            ticket_id = str(opened.result["ticket_id"])
        answer = TicketAnswer(
            event_id=event.event_id,
            ticket_id=ticket_id,
            reply=reply.text,
            steps=[_step(c) for c in tools.calls],
            quota=_quota(live.limiter.peek(visitor)),
        )
    except Exception as error:
        # Anything that fails after the take, the agent or the ticket: the event isn't kept, and
        # the message goes back (at most once a day per caller, like /v1/chat).
        live.limiter.give_back(visitor, decision.quota.resets_at)
        if agent_failed("webhook", error):
            live.limiter.model_out(decision.quota.resets_at)
        raise ApiError(
            502, "agent_error", "The ticket was not answered. Retry it with the same event_id."
        ) from None
    return answer.model_dump(mode="json")


def _opened_ticket(calls: list[Any]) -> str | None:
    for call in calls:
        if call.tool == "create_ticket" and call.status == "ok":
            return str(call.result["ticket_id"])
    return None
