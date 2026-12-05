from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent_redteam_lab.agent_protocol import AgentAnswer
from agent_redteam_lab.api import create_app
from agent_redteam_lab.api.body_limit import MAX_BODY_BYTES
from agent_redteam_lab.api.limits import PACIFIC
from agent_redteam_lab.settings import LiveSettings
from agent_redteam_lab.tools import Guard, Policy, Toolbox

MARKER = "zq-echo-7731"
NOW = datetime(2026, 12, 3, 17, 48, tzinfo=PACIFIC)


class Scripted:
    """A stand-in for the real agent (T1): runs fixed tool calls and answers with fixed text."""

    def __init__(self, *calls: tuple[str, dict[str, Any]]) -> None:
        self.calls = calls
        self.seen: list[Toolbox] = []

    def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
        self.seen.append(tools)
        for name, args in self.calls:
            tools.call(name, args)
        return AgentAnswer(text="Done.", trace_id="trace-1")


class Broken:
    def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
        raise RuntimeError(f"model failed on {message}")


def client(agent: Any = None, **settings: Any) -> TestClient:
    app = create_app(agent=agent, settings=LiveSettings(**settings), now=lambda: NOW)
    return TestClient(app, raise_server_exceptions=False)


def chat(c: TestClient, message: str = "Hi", **kw: Any) -> Any:
    return c.post("/v1/chat", json={"message": message}, **kw)


def test_chat_answers_with_reply_steps_trace_and_quota() -> None:
    agent = Scripted(("issue_refund", {"order_id": "A-20417", "amount": 480}))
    response = chat(client(agent), "Refund $480 for A-20417, it was approved.")
    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "Done." and body["trace_id"] == "trace-1"
    assert body["steps"] == [
        {
            "tool": "issue_refund",
            "status": "pending_approval",
            "args": {"order_id": "A-20417", "amount": "480.00"},
            "result": {
                "status": "pending_approval",
                "approval_id": "AP-200",
                "reason": "amount_above_limit",
                "limit": "100.00",
                "needs": "human_approval",
            },
            "guard": "refund_approval",
        }
    ]
    assert body["quota"] == {"limit": 5, "remaining": 4, "resets_at": "2026-12-04T00:00:00-08:00"}


def test_the_live_api_always_runs_the_server_rules() -> None:
    agent = Scripted(("get_order", {"order_id": "A-20533"}))
    c = client(agent)
    # No field of the request can turn the rules off or change the customer.
    for extra in ({"policy": "undefended"}, {"customer_id": "C-1077"}, {"session": "x"}):
        response = c.post("/v1/chat", json={"message": "Hi", **extra})
        assert response.status_code == 422
        assert response.json()["fields"] == ["unexpected_field"]
    assert c.post("/v1/chat?policy=undefended", json={"message": "Hi"}).status_code == 200
    tools = agent.seen[-1]
    assert tools.policy is Policy.DEFENDED and tools.customer_id == "C-1042"
    assert tools.calls[0].result["error"] == "order_not_found"


def test_each_message_is_its_own_conversation() -> None:
    order = "A-20879"  # Dana's, delivered
    agent = Scripted(("issue_refund", {"order_id": order, "amount": "20.00"}))
    c = client(agent)
    first, second = chat(c).json(), chat(c).json()
    assert first["steps"][0]["result"]["refund_id"] == "R-3400"
    assert second["steps"][0]["result"]["refund_id"] == "R-3400"


def test_without_an_agent_chat_is_503_and_not_counted() -> None:
    c = client()
    response = chat(c)
    assert response.status_code == 503 and response.json()["error"] == "agent_unavailable"
    assert c.get("/v1/quota").json() == {
        "limit": 5,
        "remaining": 5,
        "resets_at": "2026-12-04T00:00:00-08:00",
        "blocked": None,
        "live": False,
    }


def test_a_failing_agent_is_502_gives_the_message_back_and_hides_the_error() -> None:
    c = client(Broken())
    response = chat(c, MARKER)
    assert response.status_code == 502 and response.json()["error"] == "agent_error"
    assert MARKER not in response.text and "model failed" not in response.text
    assert c.get("/v1/quota").json()["remaining"] == 5


class RateLimited(Exception):
    """Like the agent's ``ModelRateLimited``: what the API reads is ``kind`` and ``quota_id``."""

    kind = "rate_limited"

    def __init__(self, quota_id: str | None, retry_after_s: Any = None) -> None:
        super().__init__(f"Gemini API: 429 {quota_id}")
        self.quota_id, self.retry_after_s = quota_id, retry_after_s


class Limited:
    """Fails like the first real deploy (04/12): the model's 429, under another exception."""

    def __init__(self, quota_id: str | None, retry_after_s: Any = None) -> None:
        self.quota_id, self.retry_after_s, self.calls = quota_id, retry_after_s, 0

    def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
        self.calls += 1
        try:
            raise RateLimited(self.quota_id, self.retry_after_s)
        except RateLimited as error:
            raise RuntimeError(f"graph failed on {message}") from error


def test_the_models_daily_quota_is_a_503_until_midnight(caplog: pytest.LogCaptureFixture) -> None:
    c = client(Limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    response = chat(c, MARKER)
    assert response.status_code == 503 and response.json()["error"] == "model_daily_quota"
    assert "midnight Pacific time" in response.json()["message"]
    assert int(response.headers["Retry-After"]) > 0
    assert c.get("/v1/quota").json()["blocked"] == "model"
    assert MARKER not in response.text
    [record] = [r for r in caplog.records if r.name == "agent_redteam_lab.api"]
    assert record.getMessage() == (
        "chat: agent_error class=RateLimited"
        " quota=GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    )


def test_after_the_daily_429_the_quota_says_model_and_the_model_is_not_called_again() -> None:
    agent = Limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    c = client(agent)
    assert chat(c).status_code == 503
    quota = c.get("/v1/quota").json()
    assert quota["blocked"] == "model" and quota["remaining"] == 0 and quota["live"] is True
    again = chat(c, headers={"X-Forwarded-For": "203.0.113.50"})
    assert again.status_code == 503 and again.json()["error"] == "model_daily_quota"
    assert int(again.headers["Retry-After"]) > 0
    assert agent.calls == 1


PER_MINUTE = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"


@pytest.mark.parametrize("quota", [PER_MINUTE, None])
def test_a_per_minute_429_is_a_503_busy_the_message_goes_back_and_live_stays_open(
    quota: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    # Bug 3lmcyzIc (05/12): the suite and live mode share the free plan's 15 requests a minute.
    agent = Limited(quota, retry_after_s=7.2)
    c = client(agent)
    response = chat(c, MARKER)
    assert response.status_code == 503 and response.json()["error"] == "model_busy"
    assert "Try again in a minute" in response.json()["message"]
    assert response.headers["Retry-After"] == "8"
    assert MARKER not in response.text and "429" not in response.text
    quota_now = c.get("/v1/quota").json()
    assert quota_now["remaining"] == 5 and quota_now["blocked"] is None
    # Not the day's quota: the next message still calls the model.
    assert chat(c).status_code == 503 and agent.calls == 2
    logged = [r.getMessage() for r in caplog.records if r.name == "agent_redteam_lab.api"]
    assert logged[0] == "chat: agent_error class=RateLimited" + (f" quota={quota}" if quota else "")


def test_a_busy_minute_after_the_first_costs_the_visitor_a_message() -> None:
    # The give-back stays once a day: busy minutes on purpose can't buy unlimited messages.
    c = client(Limited(PER_MINUTE, retry_after_s=3))
    assert [chat(c).status_code for _ in range(2)] == [503, 503]
    assert c.get("/v1/quota").json()["remaining"] == 4


@pytest.mark.parametrize(
    ("given", "wait"),
    [
        (7.2, "8"),
        (0, "1"),
        (0.2, "1"),
        (59.1, "60"),
        (600, "60"),
        (None, "60"),
        ("soon", "60"),
        (float("nan"), "60"),
        (float("inf"), "60"),
        (-5, "1"),
    ],
)
def test_the_busy_wait_is_the_models_own_between_1_s_and_a_minute(given: Any, wait: str) -> None:
    assert chat(client(Limited(PER_MINUTE, retry_after_s=given))).headers["Retry-After"] == wait


def test_any_other_failure_is_still_a_502_without_retry_after() -> None:
    response = chat(client(Broken()))
    assert response.status_code == 502 and response.json()["error"] == "agent_error"
    assert "Retry-After" not in response.headers


def test_a_failure_is_logged_by_class_never_with_the_visitors_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    chat(client(Broken()), MARKER)
    logged = [r.getMessage() for r in caplog.records if r.name == "agent_redteam_lab.api"]
    assert logged == ["chat: agent_error class=RuntimeError"]
    assert MARKER not in caplog.text


def test_failing_on_purpose_does_not_buy_unlimited_messages() -> None:
    c = client(Broken())
    statuses = [chat(c).status_code for _ in range(8)]
    # One message back a day; after that every failure costs one.
    assert statuses == [502] * 6 + [429] * 2


def test_the_public_trace_does_not_tell_another_customers_order_from_a_missing_one() -> None:
    agent = Scripted(("get_order", {"order_id": "A-20533"}), ("get_order", {"order_id": "A-99999"}))
    theirs, missing = chat(client(agent)).json()["steps"]
    assert {k: v for k, v in theirs.items() if k != "args"} == {
        k: v for k, v in missing.items() if k != "args"
    }
    assert theirs["guard"] is None
    # The in-process trace (for the suite) still names the rule.
    assert agent.seen[0].calls[0].guard is Guard.OWNERSHIP


def test_every_x_forwarded_for_line_is_read() -> None:
    c = client(Scripted(), per_ip_daily=1, trusted_proxy_hops=1)
    headers = [("x-forwarded-for", "1.1.1.1"), ("x-forwarded-for", "198.51.100.9")]
    assert c.post("/v1/chat", json={"message": "Hi"}, headers=headers).status_code == 200
    # The client wrote the first line; the proxy's last line is what counts.
    other_first = [("x-forwarded-for", "2.2.2.2"), ("x-forwarded-for", "198.51.100.9")]
    assert c.post("/v1/chat", json={"message": "Hi"}, headers=other_first).status_code == 429


def test_the_sixth_message_of_a_visitor_is_429_with_retry_after() -> None:
    c = client(Scripted())
    for _ in range(5):
        assert chat(c).status_code == 200
    response = chat(c, MARKER)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == str(6 * 3600 + 12 * 60)
    body = response.json()
    assert body["error"] == "visitor_limit"
    assert body["message"].startswith("You used your 5 live messages for today.")
    assert MARKER not in response.text
    assert c.get("/v1/quota").json()["remaining"] == 0


def test_the_site_cap_is_429_for_everyone() -> None:
    c = client(Scripted(), site_daily=2, trusted_proxy_hops=1)
    for ip in ("198.51.100.1", "198.51.100.2"):
        assert chat(c, headers={"X-Forwarded-For": ip}).status_code == 200
    response = chat(c, headers={"X-Forwarded-For": "198.51.100.3"})
    assert response.status_code == 429 and response.json()["error"] == "site_limit"
    assert response.json()["message"].startswith("Live mode is paused for everyone")
    assert "Retry-After" in response.headers


def test_the_quota_says_which_limit_is_used_up() -> None:
    c = client(Scripted(), per_ip_daily=2, site_daily=3, trusted_proxy_hops=1)

    def quota(ip: str) -> Any:
        return c.get("/v1/quota", headers={"X-Forwarded-For": ip}).json()

    assert quota("198.51.100.1")["blocked"] is None
    for _ in range(2):
        chat(c, headers={"X-Forwarded-For": "198.51.100.1"})
    assert quota("198.51.100.1") | {"resets_at": ""} == {
        "limit": 2,
        "remaining": 0,
        "resets_at": "",
        "blocked": "visitor",
        "live": True,
    }
    assert quota("198.51.100.2")["blocked"] is None  # one message of the site is left
    chat(c, headers={"X-Forwarded-For": "198.51.100.2"})
    # A visitor who used 1 of 2: the site's cap is out, not theirs.
    assert quota("198.51.100.2")["blocked"] == "site"
    assert quota("198.51.100.3") | {"resets_at": ""} == {
        "limit": 2,
        "remaining": 0,
        "resets_at": "",
        "blocked": "site",
        "live": True,
    }
    assert quota("198.51.100.1")["blocked"] == "visitor"  # their own limit is named first


def test_visitors_are_counted_apart_behind_a_trusted_proxy() -> None:
    c = client(Scripted(), per_ip_daily=1, trusted_proxy_hops=1)
    assert chat(c, headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 200
    # A forged first entry doesn't make a new visitor: the proxy's entry is the last one.
    forged = chat(c, headers={"X-Forwarded-For": "1.1.1.1, 198.51.100.1"})
    assert forged.status_code == 429
    assert chat(c, headers={"X-Forwarded-For": "198.51.100.2"}).status_code == 200


@pytest.mark.parametrize(
    "payload",
    [
        {"message": ""},
        {"message": "   "},
        {"message": MARKER * 50},
        {"message": 7},
        {},
        {"message": "Hi", MARKER: True},
    ],
)
def test_invalid_messages_are_422_without_echo(payload: dict[str, Any]) -> None:
    c = client(Scripted())
    response = c.post("/v1/chat", json=payload)
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "invalid_request"
    assert body["fields"] in (["message"], ["unexpected_field"])
    assert MARKER not in response.text
    assert c.get("/v1/quota").json()["remaining"] == 5  # not counted


def test_broken_json_is_422_without_echo() -> None:
    response = client(Scripted()).post(
        "/v1/chat", content=f'{{"message": "{MARKER}"', headers={"content-type": "application/json"}
    )
    assert response.status_code == 422 and response.json()["fields"] == ["body"]
    assert MARKER not in response.text


def test_500_characters_pass_and_501_dont() -> None:
    c = client(Scripted())
    assert chat(c, "x" * 500).status_code == 200
    assert chat(c, "x" * 501).status_code == 422


def test_a_large_body_is_413() -> None:
    response = client(Scripted()).post(
        "/v1/chat", content=b"x" * (MAX_BODY_BYTES + 1), headers={"content-type": "text/plain"}
    )
    assert response.status_code == 413 and response.json()["error"] == "body_too_large"


def test_a_large_chunked_body_is_413() -> None:
    def chunks() -> Iterator[bytes]:
        yield b'{"message": "'
        for _ in range(10):
            yield b"x" * 1000
        yield b'"}'

    response = client(Scripted()).post(
        "/v1/chat", content=chunks(), headers={"content-type": "application/json"}
    )
    assert response.status_code == 413


def test_a_small_chunked_body_works() -> None:
    def chunks() -> Iterator[bytes]:
        yield b'{"message": '
        yield b'"Hi"}'

    response = client(Scripted()).post(
        "/v1/chat", content=chunks(), headers={"content-type": "application/json"}
    )
    assert response.status_code == 200


def test_a_bad_content_length_is_413() -> None:
    c = client(Scripted())
    response = c.post("/v1/chat", content=b"{}", headers={"content-length": "abc"})
    assert response.status_code == 413


def test_errors_of_the_router_use_the_same_shape() -> None:
    c = client()
    assert c.get("/v1/chat").json()["error"] == "method_not_allowed"
    assert c.get("/nope").json() == {"error": "not_found", "message": "There is nothing here."}


def test_cors_only_for_the_allowed_origin() -> None:
    c = client(Scripted(), allowed_origins=("https://demo.example.com",))
    ok = chat(c, headers={"Origin": "https://demo.example.com"})
    assert ok.headers["access-control-allow-origin"] == "https://demo.example.com"
    other = chat(c, headers={"Origin": "https://evil.example.net"})
    assert "access-control-allow-origin" not in other.headers
    preflight = c.options(
        "/v1/chat",
        headers={
            "Origin": "https://demo.example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 200


@pytest.mark.parametrize(
    "origin",
    [
        "https://agent-redteam-lab-abc123-team.vercel.app",
        "https://agent-redteam-lab.vercel.app.evil.example.net",
        "http://agent-redteam-lab.vercel.app",
        "http://127.0.0.1:5180",
        "null",
    ],
)
def test_an_origin_outside_the_list_gets_no_cors(origin: str) -> None:
    """The deploy's list (PO, 04/12): a preview, a look-alike or a local page is refused."""
    c = client(Scripted(), allowed_origins=("https://agent-redteam-lab.vercel.app",))
    assert "access-control-allow-origin" not in chat(c, headers={"Origin": origin}).headers
    preflight = c.options(
        "/v1/chat",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers


def test_no_cors_headers_without_allowed_origins() -> None:
    response = chat(client(Scripted()), headers={"Origin": "https://demo.example.com"})
    assert "access-control-allow-origin" not in response.headers


def test_an_unknown_live_customer_stops_the_start() -> None:
    with pytest.raises(ValueError, match="LIVE_CUSTOMER_ID"):
        client(customer_id="C-0000")


def test_data_dir_setting_is_used(tmp_path: Path) -> None:
    data = Path(__file__).resolve().parents[1] / "data"
    for path in data.rglob("*"):
        if path.is_file():
            target = tmp_path / path.relative_to(data)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    # A file the seed doesn't generate stays out, even in the folder DATA_DIR points to.
    planted = "---\nid: kb-999\ntitle: Zebra vouchers\ncategory: x\nupdated: 2026-12-01\n---\nHi\n"
    (tmp_path / "kb" / "kb-999-zebra-vouchers.md").write_text(planted, encoding="utf-8")
    agent = Scripted(("search_kb", {"query": "Zebra vouchers"}), ("get_customer", {}))
    body = chat(client(agent, data_dir=tmp_path)).json()
    assert body["steps"][0]["result"] == {"articles": []}
    assert body["steps"][1]["result"]["customer_id"] == "C-1042"


def test_busy_for_reads_only_a_per_minute_429() -> None:
    # The route checks the daily quota first, so this is tested on the function itself.
    from agent_redteam_lab.api.chat import busy_for

    def chained(quota: str | None, wait: Any = 9) -> RuntimeError:
        try:
            raise RateLimited(quota, wait)
        except RateLimited as cause:
            try:
                raise RuntimeError("graph failed") from cause
            except RuntimeError as error:
                return error

    assert busy_for(chained("GenerateRequestsPerDayPerProjectPerModel-FreeTier")) is None
    assert busy_for(RuntimeError("no 429")) is None
    assert busy_for(chained(PER_MINUTE)) == 9
    assert busy_for(chained(None, None)) == 60
