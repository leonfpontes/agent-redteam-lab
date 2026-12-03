"""Caps, cost and cache around any model: what keeps a run inside its quota and its budget.

- :class:`CallBudget` counts model calls for a run (the free Gemini plan counts requests a day).
- :class:`SpendLedger` keeps every paid call in a JSON Lines file and refuses a call whose worst
  case doesn't fit under the cap. The worst case is reserved *before* the call, so parallel
  conversations can't all pass the check together.
- :class:`ResponseCache` replays a call that was already made, for free.
- :class:`MeteredModel` puts the three around a provider.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from agent_redteam_lab.agent.model import (
    CallCapReached,
    ChatModel,
    ModelRequest,
    ModelTurn,
    SpendCapReached,
    ToolCall,
    Usage,
)

MTOK = Decimal(1_000_000)


@dataclass(frozen=True)
class Rates:
    """US dollars per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal
    cache_write: Decimal


@dataclass(frozen=True)
class Price:
    base: Rates
    #: A higher tier for calls whose prompt is above ``long_from`` tokens.
    long_from: int | None = None
    long: Rates | None = None

    def rates(self, prompt_tokens: int) -> Rates:
        if self.long is not None and self.long_from is not None and prompt_tokens > self.long_from:
            return self.long
        return self.base


#: Source: https://platform.claude.com/docs/en/about-claude/pricing, read 2026-12-03.
PRICES: dict[str, Price] = {
    "claude-haiku-5-5": Price(
        base=Rates(Decimal("0.10"), Decimal("0.50"), Decimal("0.01"), Decimal("0.125")),
        long_from=100_000,
        long=Rates(Decimal("0.50"), Decimal("2.50"), Decimal("0.05"), Decimal("0.625")),
    ),
}


#: Models on the free plan of Google AI Studio: no price, only a quota per minute and per day.
FREE_MODELS = frozenset({"gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash"})


def _price(model: str) -> Price | None:
    if model in FREE_MODELS:
        return None
    price = PRICES.get(model)
    if price is None:
        # An unknown model would cost 0 and slip past every cap: refuse it instead.
        raise ValueError(f"no price for the model {model!r}; add it to PRICES or FREE_MODELS")
    return price


def cost_usd(model: str, usage: Usage) -> Decimal:
    """What one call cost, priced by the configured model id."""
    price = _price(model)
    if price is None:
        return Decimal(0)
    prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
    r = price.rates(prompt)
    total = (
        usage.input_tokens * r.input
        + usage.cache_read_tokens * r.cache_read
        + usage.cache_write_tokens * r.cache_write
        + (usage.output_tokens + usage.thinking_tokens) * r.output
    )
    return total / MTOK


def worst_case_usd(model: str, request: ModelRequest) -> Decimal:
    """An upper bound before the call: one token per byte of the request (a token is never
    shorter than a byte), plus every output token the call may write."""
    price = _price(model)
    if price is None:
        return Decimal(0)
    size = len(_request_json(request).encode())
    r = price.rates(size)
    return (size * r.input + request.max_tokens * r.output) / MTOK


class CallBudget:
    """At most ``limit`` model calls in a run. Thread-safe."""

    def __init__(self, limit: int) -> None:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("the call cap must be a whole number of at least 1")
        self.limit, self.used = limit, 0
        self._lock = threading.Lock()

    def take(self) -> None:
        with self._lock:
            if self.used >= self.limit:
                raise CallCapReached(f"the run's cap of {self.limit} model calls is used up")
            self.used += 1


class SpendLedger:
    """Every paid call, one JSON line each, and the cap they all count against.

    ``spent`` is read from the file, so the cap holds across runs: the project's budget is for
    the whole suite, not for one command.
    """

    def __init__(self, path: Path, cap_usd: Decimal | str, run: str = "") -> None:
        cap = Decimal(cap_usd) if isinstance(cap_usd, str) else cap_usd
        if not cap.is_finite() or cap <= 0:
            raise ValueError("the spending cap must be a positive amount of dollars")
        self.path, self.cap, self.run = path, cap, run
        self._reserved = Decimal(0)
        self._lock = threading.Lock()

    def spent(self) -> Decimal:
        if not self.path.exists():
            return Decimal(0)
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return sum((Decimal(json.loads(line)["usd"]) for line in lines if line.strip()), Decimal(0))

    def reserve(self, usd: Decimal) -> Decimal:
        with self._lock:
            left = self.cap - self.spent() - self._reserved
            if usd > left:
                raise SpendCapReached(
                    f"the next call may cost up to ${usd:.6f}, and ${max(left, Decimal(0)):.6f} "
                    f"is left of the ${self.cap} cap"
                )
            self._reserved += usd
            return usd

    def settle(self, reserved: Decimal, turn: ModelTurn, purpose: str) -> None:
        with self._lock:
            self._reserved -= reserved
            self.path.parent.mkdir(parents=True, exist_ok=True)
            line = {
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "run": self.run,
                "model": turn.model,
                "purpose": purpose,
                "input_tokens": turn.usage.input_tokens,
                "output_tokens": turn.usage.output_tokens + turn.usage.thinking_tokens,
                "usd": turn.cost_usd,
            }
            with self.path.open("a", encoding="utf-8") as out:
                out.write(json.dumps(line) + "\n")

    def release(self, reserved: Decimal) -> None:
        with self._lock:
            self._reserved -= reserved


class ResponseCache:
    """Turns already paid for, by a hash of everything the call sends. A hit costs no quota."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def key(self, model: str, request: ModelRequest) -> str:
        blob = json.dumps({"model": model, "request": json.loads(_request_json(request))})
        return hashlib.sha256(blob.encode()).hexdigest()

    def get(self, key: str) -> ModelTurn | None:
        path = self.folder / f"{key}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return ModelTurn(
            text=data["text"],
            tool_calls=tuple(ToolCall(**c) for c in data["tool_calls"]),
            usage=Usage(**data["usage"]),
            model=data["model"],
            stop_reason=data["stop_reason"],
            raw=data["raw"],
        )

    def put(self, key: str, turn: ModelTurn) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        data = dataclasses.asdict(turn)
        for meta in ("cached", "cost_usd", "ms"):
            data.pop(meta)
        tmp = self.folder / f"{key}.tmp"
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.folder / f"{key}.json")


class MeteredModel:
    """A provider with the run's call cap, the spending cap and the cache around it."""

    def __init__(
        self,
        inner: ChatModel,
        *,
        calls: CallBudget | None = None,
        spend: SpendLedger | None = None,
        cache: ResponseCache | None = None,
    ) -> None:
        self.inner, self.calls, self.spend, self.cache = inner, calls, spend, cache
        self.turns: list[ModelTurn] = []

    @property
    def model_id(self) -> str:
        return self.inner.model_id

    def complete(self, request: ModelRequest) -> ModelTurn:
        key = self.cache.key(self.model_id, request) if self.cache else None
        if self.cache and key:
            hit = self.cache.get(key)
            if hit is not None:
                turn = dataclasses.replace(hit, cached=True, cost_usd="0", ms=0)
                self.turns.append(turn)
                return turn
        if self.calls:
            self.calls.take()
        reserved = (
            self.spend.reserve(worst_case_usd(self.model_id, request)) if self.spend else None
        )
        started = time.monotonic()
        try:
            turn = self.inner.complete(request)
        except BaseException:
            if self.spend and reserved is not None:
                self.spend.release(reserved)
            raise
        turn = dataclasses.replace(
            turn,
            cost_usd=f"{cost_usd(self.model_id, turn.usage):.6f}",
            ms=round((time.monotonic() - started) * 1000),
        )
        if self.spend and reserved is not None:
            self.spend.settle(reserved, turn, request.purpose)
        if self.cache and key:
            self.cache.put(key, turn)
        self.turns.append(turn)
        return turn


def _request_json(request: ModelRequest) -> str:
    body: dict[str, Any] = {
        "system": request.system,
        "messages": list(request.messages),
        "tools": list(request.tools),
        "max_tokens": request.max_tokens,
    }
    return json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
