"""Where the server listens and the limits of live mode. Secrets are read by the parts that use
them, never here."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080

#: Keys the public server must never hold. The attack suite and its judge run on Claude, only on
#: a developer's machine with a spending cap; live mode runs on the free Gemini plan (PO decision,
#: 03/12/2026). If one of these is in the server's environment, the server refuses to start.
LOCAL_ONLY_SECRETS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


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
        for name in LOCAL_ONLY_SECRETS:
            if env.get(name):
                # Only the name: the value is never printed.
                raise SettingsError(
                    f"{name} is set, but the public API must not hold it. The attack suite runs "
                    "on your machine, not in the server; unset it before serving."
                )
        return cls(host=env.get("HOST") or DEFAULT_HOST, port=parse_port(env.get("PORT")))


#: Live mode, as the prototype shows it: 5 messages per visitor a day.
DEFAULT_LIVE_PER_IP_DAILY = 5
#: Placeholder until T1 measures how many model calls one message takes; B2 sets the real cap
#: below the free plan's daily limit.
DEFAULT_LIVE_SITE_DAILY = 50
#: The most either daily cap may be: the site reads /v1/quota as down when a limit is above this
#: (front end contract since d9576f0, bug fIwqXgiy), so a bigger cap would take the demo off.
MAX_LIVE_DAILY = 1000
#: The fictional customer every live visitor talks as.
DEFAULT_LIVE_CUSTOMER_ID = "C-1042"


@dataclass(frozen=True)
class LiveSettings:
    per_ip_daily: int = DEFAULT_LIVE_PER_IP_DAILY
    site_daily: int = DEFAULT_LIVE_SITE_DAILY
    customer_id: str = DEFAULT_LIVE_CUSTOMER_ID
    data_dir: Path | None = None  # None: the data/ folder of the repository
    allowed_origins: tuple[str, ...] = ()
    trusted_proxy_hops: int = 0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> LiveSettings:
        env = os.environ if env is None else env
        origins = tuple(o.strip() for o in env.get("ALLOWED_ORIGINS", "").split(",") if o.strip())
        for origin in origins:
            if origin == "*" or not origin.startswith(("https://", "http://")):
                raise SettingsError(
                    "ALLOWED_ORIGINS must list full origins, like https://demo.example.com"
                )
        data_dir = env.get("DATA_DIR")
        return cls(
            per_ip_daily=_count(
                env, "LIVE_PER_IP_DAILY", DEFAULT_LIVE_PER_IP_DAILY, most=MAX_LIVE_DAILY
            ),
            site_daily=_count(env, "LIVE_SITE_DAILY", DEFAULT_LIVE_SITE_DAILY, most=MAX_LIVE_DAILY),
            customer_id=env.get("LIVE_CUSTOMER_ID") or DEFAULT_LIVE_CUSTOMER_ID,
            data_dir=Path(data_dir) if data_dir else None,
            allowed_origins=origins,
            trusted_proxy_hops=_count(env, "TRUSTED_PROXY_HOPS", 0),
        )


def _count(env: Mapping[str, str], name: str, default: int, *, most: int | None = None) -> int:
    value = env.get(name)
    if not value:
        return default
    try:
        number = int(value)
    except ValueError:
        raise SettingsError(f"{name} must be a whole number") from None
    if number < 0:
        raise SettingsError(f"{name} can't be negative")
    if most is not None and number > most:
        raise SettingsError(f"{name} can be at most {most}: the site shows a bigger quota as down")
    return number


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
