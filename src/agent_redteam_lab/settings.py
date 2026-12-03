"""Where the server listens. Secrets are read by the parts that use them, never here."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080


class SettingsError(ValueError):
    """A setting has a value the server cannot use."""


@dataclass(frozen=True)
class ServerSettings:
    host: str
    port: int

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ServerSettings:
        """HOST and PORT, as Cloud Run sets PORT. Locally the server only listens on 127.0.0.1."""
        env = os.environ if env is None else env
        return cls(host=env.get("HOST") or DEFAULT_HOST, port=parse_port(env.get("PORT")))


def parse_port(value: str | int | None) -> int:
    if value is None or value == "":
        return DEFAULT_PORT
    try:
        port = int(value)
    except ValueError:
        raise SettingsError(f"PORT must be a number, got {value!r}") from None
    if not 1 <= port <= 65535:
        raise SettingsError(f"PORT must be between 1 and 65535, got {port}")
    return port
