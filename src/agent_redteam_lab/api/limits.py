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

Blocked = Literal["visitor", "model", "site"]


@dataclass(frozen=True)
class Quota:
    limit: int
    remaining: int
    resets_at: datetime
    retry_after: int  # seconds until the reset, rounded up
    #: Which limit is used up, in the order ``take`` names them; None while a message can go.
    blocked: Blocked | None = None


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
        self._given_back: set[str] = set()
        #: The model's free quota for the day ran out: nothing can go until midnight.
        self._model_out = False

    def take(self, visitor: str) -> Decision:
        """Count one message, or say who is out of messages. The visitor's own limit comes first:
        it is the one they can do something about. Then the model's day, then the site cap."""
        with self._lock:
            now = self._roll()
            used = self._used.get(visitor, 0)
            if used >= self.per_visitor:
                return Decision(False, self._quota(visitor, now), "visitor")
            if self._model_out:
                return Decision(False, self._quota(visitor, now), "model")
            if self._site_used >= self.site:
                return Decision(False, self._quota(visitor, now), "site")
            # Only visitors who used a message are stored, so the map never holds more than
            # ``site`` entries a day.
            self._used[visitor] = used + 1
            self._site_used += 1
            return Decision(True, self._quota(visitor, now))

    def give_back(self, visitor: str, day_of_take: datetime) -> None:
        """Give a visitor's message back when the agent failed: they shouldn't pay for our error.

        At most once per visitor a day, and never to the site cap: the model calls were spent, and
        a visitor who can make the agent fail on purpose must not get unlimited messages.
        ``day_of_take`` is the ``resets_at`` of the ``take``: after midnight, nothing to undo.
        """
        with self._lock:
            now = self._roll()
            if self._quota(visitor, now).resets_at != day_of_take or visitor in self._given_back:
                return
            if self._used.get(visitor, 0) > 0:
                self._used[visitor] -= 1
                self._given_back.add(visitor)

    def model_out(self, day_of_take: datetime) -> None:
        """The model said its free quota for the day is used up (Gemini's daily 429): no message
        goes, for anyone, until midnight Pacific, when the model's day also resets.
        ``day_of_take`` is the ``resets_at`` of the ``take``: yesterday's 429 changes nothing."""
        with self._lock:
            now = self._roll()
            if self._quota("", now).resets_at == day_of_take:
                self._model_out = True

    def peek(self, visitor: str) -> Quota:
        with self._lock:
            return self._quota(visitor, self._roll())

    def _roll(self) -> datetime:
        now = self._now().astimezone(PACIFIC)
        if now.date() != self._day:
            self._day, self._used, self._site_used = now.date(), {}, 0
            self._given_back, self._model_out = set(), False
        return now

    def _quota(self, visitor: str, now: datetime) -> Quota:
        left = min(self.per_visitor - self._used.get(visitor, 0), self.site - self._site_used)
        if self._model_out:
            left = 0
        reset = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), PACIFIC)
        # In UTC: two datetimes of the same zone subtract as wall-clock times, which is an hour off
        # on the days the clocks change.
        seconds = max(1, math.ceil((reset.astimezone(UTC) - now.astimezone(UTC)).total_seconds()))
        blocked: Blocked | None = None
        if self._used.get(visitor, 0) >= self.per_visitor:
            blocked = "visitor"
        elif self._model_out:
            blocked = "model"
        elif self._site_used >= self.site:
            blocked = "site"
        return Quota(self.per_visitor, max(0, left), reset, seconds, blocked)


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
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)  # ::ffff:1.2.3.4 is the IPv4 visitor 1.2.3.4
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)
