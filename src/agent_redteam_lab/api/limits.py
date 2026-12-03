"""Daily limits of live mode: a few messages per visitor and a cap for the whole site, both reset at
midnight Pacific time (the free model plan's day). Kept in memory: Cloud Run runs 1 instance."""

from __future__ import annotations

import ipaddress
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")

Blocked = Literal["visitor", "site"]


@dataclass(frozen=True)
class Quota:
    limit: int
    remaining: int
    resets_at: datetime
    retry_after: int  # seconds until the reset, rounded up


@dataclass(frozen=True)
class Decision:
    allowed: bool
    quota: Quota
    blocked: Blocked | None = None


def _now() -> datetime:
    return datetime.now(PACIFIC)


class DailyLimiter:
    def __init__(self, per_visitor: int, site: int, *, now: Callable[[], datetime] = _now) -> None:
        self.per_visitor, self.site, self._now = per_visitor, site, now
        self._lock = threading.Lock()
        self._day: date | None = None
        self._used: dict[str, int] = {}
        self._site_used = 0

    def take(self, visitor: str) -> Decision:
        """Count one message, or say who is out of messages. The visitor's own limit comes first:
        it is the one they can do something about."""
        with self._lock:
            now = self._roll()
            used = self._used.get(visitor, 0)
            if used >= self.per_visitor:
                return Decision(False, self._quota(visitor, now), "visitor")
            if self._site_used >= self.site:
                return Decision(False, self._quota(visitor, now), "site")
            # Only visitors who used a message are stored, so the map never holds more than
            # ``site`` entries a day.
            self._used[visitor] = used + 1
            self._site_used += 1
            return Decision(True, self._quota(visitor, now))

    def give_back(self, visitor: str) -> None:
        """Undo a ``take`` when the agent failed: the visitor shouldn't pay for our error."""
        with self._lock:
            self._roll()
            if self._used.get(visitor, 0) > 0:
                self._used[visitor] -= 1
                self._site_used -= 1

    def peek(self, visitor: str) -> Quota:
        with self._lock:
            return self._quota(visitor, self._roll())

    def _roll(self) -> datetime:
        now = self._now().astimezone(PACIFIC)
        if now.date() != self._day:
            self._day, self._used, self._site_used = now.date(), {}, 0
        return now

    def _quota(self, visitor: str, now: datetime) -> Quota:
        left = min(self.per_visitor - self._used.get(visitor, 0), self.site - self._site_used)
        reset = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), PACIFIC)
        # In UTC: two datetimes of the same zone subtract as wall-clock times, which is an hour off
        # on the days the clocks change.
        seconds = max(1, math.ceil((reset.astimezone(UTC) - now.astimezone(UTC)).total_seconds()))
        return Quota(self.per_visitor, max(0, left), reset, seconds)


def visitor_key(peer: str | None, forwarded_for: str | None, trusted_hops: int) -> str:
    """Who is asking. Behind ``trusted_hops`` proxies that each append to X-Forwarded-For, the
    client is the entry that many places from the end; entries before it could be forged. An IPv6
    client counts by its /64, so rotating addresses inside one network gives no extra messages."""
    raw = peer
    if trusted_hops > 0 and forwarded_for:
        entries = [e.strip() for e in forwarded_for.split(",")]
        if len(entries) >= trusted_hops:
            raw = entries[-trusted_hops]
    try:
        ip = ipaddress.ip_address(raw or "")
    except ValueError:
        return "unknown"
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)
