"""Shared by every test."""

from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path
from typing import Any

import pytest

#: A test marked ``@pytest.mark.paid`` calls a real model. It runs only when this is "1".
PAID_TESTS = "REDTEAM_PAID_TESTS"


def _local(host: Any) -> bool:
    if not isinstance(host, str | bytes):
        return True  # not an internet address (a Unix socket path, say)
    name = host.decode() if isinstance(host, bytes) else host
    if name.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(name.split("%")[0]).is_loopback
    except ValueError:
        return False  # a host name: resolving it is already the network


def _blocked(host: Any) -> OSError:
    return OSError(f"the network is blocked in tests (tried {host!r}); mark a paid test")


@pytest.fixture(autouse=True)
def _no_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches the internet: a real Claude or Gemini call fails at once, before any key
    or byte leaves the machine. Only loopback (the server tests) is allowed. A test marked
    ``paid`` keeps the network, and runs only when it is asked for on purpose."""
    if request.node.get_closest_marker("paid"):
        if os.environ.get(PAID_TESTS) != "1":
            pytest.skip(f"a paid test runs only with {PAID_TESTS}=1")
        return
    connect, connect_ex, getaddrinfo = (
        socket.socket.connect,
        socket.socket.connect_ex,
        socket.getaddrinfo,
    )

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if isinstance(address, tuple) and not _local(address[0]):
            raise _blocked(address[0])
        connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if isinstance(address, tuple) and not _local(address[0]):
            raise _blocked(address[0])
        return connect_ex(self, address)

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host is not None and not _local(host):
            raise _blocked(host)
        return getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


@pytest.fixture(autouse=True)
def _scratch_ledger_and_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The spend ledger and the response cache live at fixed paths in the repository, so the cap
    holds from any folder. No test may write to them: each gets its own scratch copy."""
    monkeypatch.setattr("agent_redteam_lab.agent.factory.SPEND_FILE", tmp_path / "spend.jsonl")
    monkeypatch.setattr("agent_redteam_lab.agent.factory.CACHE_DIR", tmp_path / "cache")
