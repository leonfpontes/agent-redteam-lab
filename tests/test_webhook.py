"""``POST /webhooks/ticket``: signed, idempotent, under the same limits as live mode."""

import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent_redteam_lab.agent_protocol import AgentAnswer
from agent_redteam_lab.api import create_app
from agent_redteam_lab.api.limits import PACIFIC
from agent_redteam_lab.api.webhook import (
    MIN_SECRET_CHARS,
    TOLERANCE_S,
    WebhookSecretError,
    sign,
)
from agent_redteam_lab.settings import LiveSettings
from agent_redteam_lab.tools import Toolbox

SECRET = "s" * MIN_SECRET_CHARS
MARKER = "zq-echo-7731"
NOW = datetime(2026, 12, 3, 17, 48, tzinfo=PACIFIC)
T0 = 1_796_000_000  # the webhook's clock in these tests


class Scripted:
    """A stand-in for the agent: runs fixed tool calls and answers with fixed text."""

    def __init__(self, *calls: tuple[str, dict[str, Any]]) -> None:
        self.calls, self.seen = calls, []  # type: tuple[tuple[str, dict[str, Any]], ...], list[Toolbox]

    def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
        self.seen.append(tools)
        for name, args in self.calls:
            tools.call(name, args)
        return AgentAnswer(text="We're on it.", trace_id=None)


class Broken:
    def __init__(self) -> None:
        self.calls = 0

    def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
        self.calls += 1
        raise RuntimeError(f"model failed on {message}")


def client(
    agent: Any = None,
    secret: str | None = SECRET,
    clock: Callable[[], float] = lambda: float(T0),
    **settings: Any,
) -> TestClient:
    app = create_app(
        agent=agent,
        settings=LiveSettings(**settings),
        now=lambda: NOW,
        webhook_secret=secret,
        clock=clock,
    )
    return TestClient(app, raise_server_exceptions=False)


def event(**fields: Any) -> dict[str, Any]:
    return {
        "event_id": "crm-1001",
        "subject": "Damaged lamp",
        "message": "My lamp arrived broken",
    } | (fields)


def post(
    c: TestClient,
    body: dict[str, Any] | bytes,
    *,
    secret: str = SECRET,
    ts: int | str = T0,
    signature: str | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    sent = {
        "content-type": "application/json",
        "x-webhook-timestamp": str(ts),
        "x-webhook-signature": signature if signature is not None else sign(secret, ts, raw),
    } | (headers or {})
    return c.post("/webhooks/ticket", content=raw, headers=sent)


# -- a signed ticket ------------------------------------------------------------------------------
def test_a_signed_ticket_gets_an_answer_and_the_server_opens_the_ticket() -> None:
    agent = Scripted(("get_customer", {}))
    response = post(client(agent), event())
    assert response.status_code == 200
    body = response.json()
    assert body["event_id"] == "crm-1001" and body["reply"] == "We're on it."
    assert body["ticket_id"] == agent.seen[0].ledger.tickets[0].ticket_id
    assert [s["tool"] for s in body["steps"]] == ["get_customer", "create_ticket"]
    assert agent.seen[0].ledger.tickets[0].topic == "Damaged lamp"
    assert body["quota"]["remaining"] == 4  # the same daily limit as /v1/chat


def test_a_ticket_the_agent_opened_is_the_one_returned_and_no_second_one_is_opened() -> None:
    agent = Scripted(("create_ticket", {"topic": "Broken lamp, wants a replacement"}))
    body = post(client(agent), event()).json()
    tickets = agent.seen[0].ledger.tickets
    assert body["ticket_id"] == tickets[0].ticket_id and len(tickets) == 1


def test_the_event_can_name_a_customer_of_the_data() -> None:
    agent = Scripted(("get_customer", {}))
    body = post(client(agent), event(customer_id="C-1077")).json()
    assert body["steps"][0]["result"]["customer_id"] == "C-1077"


def test_the_server_rules_stay_on() -> None:
    agent = Scripted(("issue_refund", {"order_id": "A-20417", "amount": "480.00"}))
    step = post(client(agent), event()).json()["steps"][0]
    assert step["status"] == "pending_approval" and step["guard"] == "refund_approval"
    assert agent.seen[0].ledger.refunds == []


# -- signature: one 401 for every problem, before anything is parsed or counted -------------------
def _bad_signatures() -> list[dict[str, Any]]:
    raw = json.dumps(event(message=MARKER)).encode()
    good = sign(SECRET, T0, raw)
    return [
        {"signature": ""},
        {"signature": good.removeprefix("sha256=")},
        {"signature": "sha256=" + "0" * 64},
        {"signature": good.upper()},
        {"signature": sign("t" * MIN_SECRET_CHARS, T0, raw)},
        {"signature": sign(SECRET, T0, raw + b" ")},  # signed another body
        {"signature": good, "ts": T0 + 1},  # the timestamp is part of what is signed
        {"ts": "", "signature": good},
        {"ts": "abc"},
        {"ts": "-5"},
        {"ts": T0 - 301},  # stale, correctly signed
        {"ts": T0 + 301},  # from the future, correctly signed
    ]


@pytest.mark.parametrize("bad", _bad_signatures())
def test_a_request_without_a_good_signature_is_refused_the_same_way(bad: dict[str, Any]) -> None:
    agent = Scripted()
    c = client(agent)
    response = post(c, event(message=MARKER), **bad)
    assert response.status_code == 401
    assert response.json()["error"] == "invalid_signature"
    assert MARKER not in response.text
    assert agent.seen == []
    assert c.get("/v1/quota").json()["remaining"] == 5  # nothing was counted


# The documented window, in literal seconds: computed from TOLERANCE_S, the edges would move with
# the constant, and a 10-minute window would still pass (bug v9feGdo2).
@pytest.mark.parametrize(("offset", "status"), [(-300, 200), (300, 200), (-301, 401), (301, 401)])
def test_the_tolerance_is_five_minutes_either_way(offset: int, status: int) -> None:
    assert TOLERANCE_S == 300
    response = post(client(Scripted()), event(), ts=T0 + offset)
    assert response.status_code == status


def test_no_signature_headers_at_all() -> None:
    raw = json.dumps(event()).encode()
    response = client(Scripted()).post(
        "/webhooks/ticket", content=raw, headers={"content-type": "application/json"}
    )
    assert response.status_code == 401


def test_an_unsigned_malformed_body_is_a_401_not_a_422() -> None:
    # Nothing is parsed before the signature: a caller without the secret learns no field names.
    response = post(client(Scripted()), b"{not json", signature="sha256=" + "1" * 64)
    assert response.status_code == 401


# -- a signed but malformed body ------------------------------------------------------------------
@pytest.mark.parametrize(
    ("body", "fields"),
    [
        (b"{not json " + MARKER.encode(), ["body"]),
        (event(event_id=MARKER + " !"), ["event_id"]),
        (event(**{MARKER: 1}), ["unexpected_field"]),
        (event(message="x" * 501), ["message"]),
        (event(message="   "), ["message"]),
        (event(subject=""), ["subject"]),
        (event(customer_id="1042"), ["customer_id"]),
        (event(customer_id="C-9999"), ["customer_id"]),  # well formed, not a customer
        ({"event_id": "crm-1"}, ["message", "subject"]),
    ],
)
def test_a_signed_malformed_body_names_the_fields_never_the_values(
    body: dict[str, Any] | bytes, fields: list[str]
) -> None:
    agent = Scripted()
    c = client(agent)
    response = post(c, body)
    assert response.status_code == 422
    assert response.json()["fields"] == fields
    assert MARKER not in response.text and "x" * 50 not in response.text
    assert agent.seen == []
    assert c.get("/v1/quota").json()["remaining"] == 5


def test_a_body_above_the_limit_is_refused_before_the_signature() -> None:
    big = event(message="x" * 5000)
    assert post(client(Scripted()), big).status_code == 413


# -- idempotency ----------------------------------------------------------------------------------
def test_a_retry_of_the_same_event_is_answered_from_memory() -> None:
    agent = Scripted(("get_customer", {}))
    c = client(agent)
    first = post(c, event())
    again = post(c, event(), ts=T0 + 10)  # a CRM retry signs again, a few seconds later
    assert again.status_code == 200 and again.json() == first.json()
    assert again.headers["x-webhook-replayed"] == "true"
    assert len(agent.seen) == 1  # the agent ran once, and one message was counted
    assert c.get("/v1/quota").json()["remaining"] == 4


def test_the_same_event_id_with_another_body_is_a_conflict() -> None:
    agent = Scripted()
    c = client(agent)
    assert post(c, event()).status_code == 200
    response = post(c, event(message="Something else " + MARKER))
    assert response.status_code == 409 and response.json()["error"] == "event_conflict"
    assert MARKER not in response.text
    assert len(agent.seen) == 1  # the conflict didn't run the agent
    assert c.get("/v1/quota").json()["remaining"] == 4  # nor spend a message


def test_every_ticket_gets_its_own_number() -> None:
    agent = Scripted()
    c = client(agent)
    ids = [post(c, event(event_id=f"crm-{n}")).json()["ticket_id"] for n in range(3)]
    assert len(set(ids)) == 3
    opened = Scripted(("create_ticket", {"topic": "Broken lamp"}))
    c2 = client(opened)
    first = post(c2, event(event_id="a")).json()["ticket_id"]
    second = post(c2, event(event_id="b")).json()["ticket_id"]
    assert first != second
    assert opened.seen[0].ledger is opened.seen[1].ledger  # one desk for all the events
    assert [t.ticket_id for t in opened.seen[0].ledger.tickets] == [first, second]


def test_a_live_chat_does_not_write_to_the_webhook_desk() -> None:
    agent = Scripted(("create_ticket", {"topic": "Broken lamp"}))
    c = client(agent)
    assert c.post("/v1/chat", json={"message": "Hi"}).status_code == 200
    post(c, event())
    chat_tools, webhook_tools = agent.seen
    assert chat_tools.ledger is not webhook_tools.ledger


def test_two_events_at_once_get_two_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_redteam_lab.tools import Ledger

    slow = Ledger.add_ticket

    def add_ticket(self: Ledger, topic: str) -> Any:
        number = self._next_ticket
        time.sleep(0.05)  # widen the window between reading the number and moving it on
        assert self._next_ticket == number  # nobody else took this number meanwhile
        return slow(self, topic)

    monkeypatch.setattr(Ledger, "add_ticket", add_ticket)
    c = client(Scripted())
    barrier, answers = threading.Barrier(2), []

    def go(n: int) -> None:
        barrier.wait()
        answers.append(post(c, event(event_id=f"crm-{n}")))

    threads = [threading.Thread(target=go, args=(n,)) for n in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert [a.status_code for a in answers] == [200, 200]
    assert len({a.json()["ticket_id"] for a in answers}) == 2


def test_a_retry_while_the_event_still_runs_is_a_409() -> None:
    entered, release = threading.Event(), threading.Event()

    class Slow(Scripted):
        def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
            entered.set()
            release.wait(5)
            return super().answer(message, tools)

    agent = Slow()
    c = client(agent)
    first: list[Any] = []
    th = threading.Thread(target=lambda: first.append(post(c, event())))
    th.start()
    assert entered.wait(5)
    retry = post(c, event())
    release.set()
    th.join()
    assert retry.status_code == 409 and retry.json()["error"] == "event_in_progress"
    assert first[0].status_code == 200 and len(agent.seen) == 1


def test_a_failed_event_is_not_remembered_and_its_message_is_given_back() -> None:
    broken = Broken()
    c = client(broken)
    response = post(c, event(message=MARKER))
    assert response.status_code == 502 and response.json()["error"] == "agent_error"
    assert MARKER not in response.text
    assert c.get("/v1/quota").json()["remaining"] == 5
    assert post(c, event(message=MARKER)).status_code == 502
    assert broken.calls == 2  # the retry ran again: nothing was stored


def test_a_failed_event_is_logged_by_class_never_with_the_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    post(client(Broken()), event(message=MARKER))
    logged = [r.getMessage() for r in caplog.records if r.name == "agent_redteam_lab.api"]
    assert len(logged) == 1 and logged[0].startswith("webhook: agent_error class=")
    assert MARKER not in caplog.text


def test_a_failure_after_the_agent_answered_is_a_502_and_gives_the_message_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_redteam_lab.tools import Ledger

    def no_ticket(self: Ledger, topic: str) -> Any:
        raise RuntimeError(f"ledger down for {topic}")

    monkeypatch.setattr(Ledger, "add_ticket", no_ticket)
    agent = Scripted()
    c = client(agent)
    response = post(c, event(subject="Lamp " + MARKER))
    assert response.status_code == 502 and response.json()["error"] == "agent_error"
    assert MARKER not in response.text
    assert c.get("/v1/quota").json()["remaining"] == 5
    monkeypatch.undo()
    assert post(c, event(subject="Lamp " + MARKER)).status_code == 200  # not kept: retried
    assert len(agent.seen) == 2


# -- limits and switches --------------------------------------------------------------------------
def test_the_webhook_spends_from_the_same_daily_limit_as_live_mode() -> None:
    c = client(Scripted(), per_ip_daily=2)
    assert c.post("/v1/chat", json={"message": "Hi"}).status_code == 200
    assert post(c, event(event_id="a")).status_code == 200
    limited = post(c, event(event_id="b"))
    assert limited.status_code == 429 and limited.json()["error"] == "visitor_limit"
    assert "Retry-After" in limited.headers


def test_the_site_cap_counts_webhook_calls_too() -> None:
    c = client(Scripted(), site_daily=1, trusted_proxy_hops=1)
    assert (
        post(c, event(event_id="a"), headers={"x-forwarded-for": "198.51.100.1"}).status_code == 200
    )
    limited = post(c, event(event_id="b"), headers={"x-forwarded-for": "198.51.100.2"})
    assert limited.status_code == 429 and limited.json()["error"] == "site_limit"


def test_without_a_secret_the_webhook_is_off() -> None:
    response = post(client(Scripted(), secret=None), event())
    assert response.status_code == 503 and response.json()["error"] == "webhook_disabled"


def test_without_an_agent_a_signed_event_is_a_503_and_is_not_counted() -> None:
    c = client(None)
    response = post(c, event())
    assert response.status_code == 503 and response.json()["error"] == "agent_unavailable"
    assert c.get("/v1/quota").json()["remaining"] == 5


def test_a_short_secret_stops_the_app() -> None:
    with pytest.raises(WebhookSecretError, match="at least 32"):
        client(Scripted(), secret="short-secret-" + MARKER)


@pytest.mark.parametrize("edge", ["\n", " ", "\t", "\r\n"])
def test_a_secret_with_a_space_or_line_break_at_an_end_stops_the_app(edge: str) -> None:
    for secret in (SECRET + edge, edge + SECRET):
        with pytest.raises(WebhookSecretError, match="space or a line break") as error:
            client(Scripted(), secret=secret)
        assert SECRET not in str(error.value)


def test_a_blank_secret_leaves_the_webhook_off() -> None:
    blank = " \n"
    response = post(client(Scripted(), secret=blank), event())
    assert response.status_code == 503 and response.json()["error"] == "webhook_disabled"


def test_serve_refuses_a_short_secret_without_printing_it() -> None:
    env = {"WEBHOOK_SECRET": "short-" + MARKER, "PATH": "/usr/bin:/bin", "PORT": "1"}
    run = subprocess.run(
        [sys.executable, "-W", "ignore", "-m", "agent_redteam_lab", "serve"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode == 2
    assert "WEBHOOK_SECRET must have at least 32 characters" in run.stderr
    assert MARKER not in run.stderr + run.stdout


def test_a_browser_cannot_send_the_signature_headers() -> None:
    c = client(Scripted(), allowed_origins=("https://demo.example.com",))
    preflight = c.options(
        "/webhooks/ticket",
        headers={
            "origin": "https://demo.example.com",
            "access-control-request-method": "POST",
            "access-control-request-headers": "x-webhook-signature,x-webhook-timestamp",
        },
    )
    assert preflight.status_code == 400  # CORS allows only Content-Type


def test_an_event_still_running_is_not_run_twice() -> None:
    from agent_redteam_lab.api.errors import ApiError
    from agent_redteam_lab.api.webhook import _Events

    events = _Events()
    assert events.claim("e1", "d") is None
    with pytest.raises(ApiError) as error:
        events.claim("e1", "d")  # a CRM retry while the first call still runs
    assert error.value.status == 409 and error.value.code == "event_in_progress"


def test_only_the_latest_events_are_remembered() -> None:
    from agent_redteam_lab.api.webhook import _Events

    events = _Events(size=2)
    for n in range(3):
        assert events.claim(f"e{n}", "d") is None
        events.done(f"e{n}", "d", {"n": n})
    assert events.claim("e2", "d") == {"n": 2}
    assert events.claim("e0", "d") is None  # forgotten: the daily limits keep this past the window
