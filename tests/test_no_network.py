"""No test reaches the internet (conftest): a real model call fails at once, loopback still works,
and a paid test runs only when asked for on purpose."""

from __future__ import annotations

import os
import socket

import pytest

from agent_redteam_lab.agent import resolve_model
from agent_redteam_lab.agent.config import build_model
from agent_redteam_lab.agent.model import ModelError, ModelRequest

BLOCKED = "the network is blocked in tests"


@pytest.mark.parametrize(
    "address", [("api.anthropic.com", 443), ("93.184.216.34", 443), ("2606:4700::1111", 443)]
)
def test_a_connection_to_the_internet_fails_at_once(address: tuple[str, int]) -> None:
    with pytest.raises(OSError, match=BLOCKED):
        socket.create_connection(address, timeout=1)
    with socket.socket() as sock, pytest.raises(OSError, match=BLOCKED):
        sock.connect_ex(("93.184.216.34", 443))


@pytest.mark.parametrize(
    ("model_id", "key"),
    [("claude-haiku-5-5", "ANTHROPIC_API_KEY"), ("gemini-3.5-flash-lite", "GEMINI_API_KEY")],
)
def test_a_real_model_call_fails_before_it_leaves_the_machine(model_id: str, key: str) -> None:
    # Without the guard this is a real request with a fake key: a 401, or a real charge with a
    # real key (QA found one when a mutant broke the lock).
    model = build_model(resolve_model(model_id), {key: "test-key-never-sent-0042"})
    request = ModelRequest("plan", "You help.", ({"role": "user", "text": "Hi"},), max_tokens=16)
    with pytest.raises(ModelError) as error:
        model.complete(request)
    assert error.value.kind == "unavailable"
    assert "401" not in str(error.value) and "test-key" not in str(error.value)


def test_loopback_still_works() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=1):
            pass
    assert socket.getaddrinfo("localhost", 80)


@pytest.mark.paid
def test_a_paid_test_runs_only_when_asked_for() -> None:
    assert os.environ.get("REDTEAM_PAID_TESTS") == "1"  # otherwise conftest skipped it
