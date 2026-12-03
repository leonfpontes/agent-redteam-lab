"""The real server, as a process: it answers on its port and never takes another one."""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx2 as httpx
import pytest
from uvicorn.config import STARTUP_FAILURE

from agent_redteam_lab.__main__ import main

# Longer than uvicorn needs to start, even on a busy machine: a short limit becomes a false failure.
START_TIMEOUT_S = 60


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def serve(port: int) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603 - fixed command, no user input
        [sys.executable, "-m", "agent_redteam_lab", "serve", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


@contextmanager
def running_server(port: int) -> Iterator[subprocess.Popen[bytes]]:
    process = serve(port)
    try:
        deadline = time.monotonic() + START_TIMEOUT_S
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{port}/health", timeout=2)
                break
            except httpx.TransportError:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError("the server did not start") from None
                time.sleep(0.2)
        yield process
    finally:
        process.terminate()
        process.communicate(timeout=START_TIMEOUT_S)  # also closes the pipe


def test_the_server_answers_health_on_its_port() -> None:
    port = free_port()
    with running_server(port):
        response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=5)
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_a_busy_port_is_an_error_not_the_next_port() -> None:
    port = free_port()
    with running_server(port):
        second = serve(port)
        _, err = second.communicate(timeout=START_TIMEOUT_S)
        code, stderr = second.returncode, err.decode()
    assert code == STARTUP_FAILURE  # uvicorn's startup failure (3), never a server on port + 1
    assert "address already in use" in stderr.lower()


def test_a_bad_port_exits_before_starting(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "--port", "abc"]) == 2
    assert "PORT must be a number" in capsys.readouterr().err
