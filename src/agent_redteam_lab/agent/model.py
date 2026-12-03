"""What the graph needs from a model, whichever company serves it.

The graph speaks in plain, JSON-ready messages. Each provider (``providers/``) turns them into
its own API's format and back, so the model is a configuration choice, never a code change.

Messages in a conversation:

- ``{"role": "user", "text": str}``
- ``{"role": "assistant", "text": str, "tool_calls": [{"id", "name", "args"}], "raw": Any}``
  (``raw`` is what the provider needs to replay its own turn, like Gemini's thought signatures)
- ``{"role": "tool", "call_id": str, "name": str, "content": str}``
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

Message = dict[str, Any]

#: A call with less time than this left isn't started: it would only time out.
MIN_CALL_S = 2.0


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    #: Reasoning tokens, when the provider reports them apart (they are billed as output).
    thinking_tokens: int = 0


@dataclass(frozen=True)
class ModelRequest:
    """One call. ``purpose`` names the graph step (``classify``, ``plan``) for the trace."""

    purpose: str
    system: str
    messages: tuple[Message, ...]
    tools: tuple[dict[str, Any], ...] = ()
    max_tokens: int = 1024
    #: ``time.monotonic()`` by which the whole answer must be done (live mode). Providers shorten
    #: their timeout to fit; it is not part of what the model sees, nor of the cache key.
    deadline: float | None = None

    def time_left(self) -> float | None:
        """Seconds until the deadline, or None without one. Raises once there's no time left."""
        if self.deadline is None:
            return None
        left = self.deadline - time.monotonic()
        if left < MIN_CALL_S:
            raise ModelDeadline("the answer's time limit ran out before the next model call")
        return left


@dataclass(frozen=True)
class ModelTurn:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    stop_reason: str = ""
    #: The provider's own copy of this turn, replayed on the next call. JSON-ready.
    raw: Any = None
    #: Filled by the metering layer, not by providers.
    cached: bool = False
    cost_usd: str = "0"
    ms: int = 0

    def message(self) -> Message:
        """This turn as a conversation message."""
        return {
            "role": "assistant",
            "text": self.text,
            "tool_calls": [{"id": c.id, "name": c.name, "args": c.args} for c in self.tool_calls],
            "raw": self.raw,
        }


class ChatModel(Protocol):
    """A model the graph can call. ``model_id`` is what the trace and the price table use."""

    @property
    def model_id(self) -> str: ...

    def complete(self, request: ModelRequest) -> ModelTurn:
        """One call. Raise a :class:`ModelError` subclass on failure; never return half a turn."""
        ...


class ModelError(Exception):
    """The model could not answer. The API turns any of these into a 502; the suite records the
    kind and stops or retries. The message never carries a key or the visitor's text."""

    kind = "model_error"


class ModelRateLimited(ModelError):
    """The provider said 429. For Gemini's free plan the error names the quota it hit
    (per minute or per day), which is how the real limits get measured."""

    kind = "rate_limited"

    def __init__(
        self,
        message: str,
        *,
        retry_after_s: float | None = None,
        quota_id: str | None = None,
        quota_value: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retry_after_s, self.quota_id, self.quota_value = retry_after_s, quota_id, quota_value


class ModelUnavailable(ModelError):
    """Timeout, connection error, 5xx, or a reply the code can't read."""

    kind = "unavailable"


class ModelRefused(ModelError):
    """The request was refused for a reason a retry won't fix (bad key, bad request)."""

    kind = "refused"


class CallCapReached(ModelError):
    """The run's cap on model calls is used up. Raised before the call, so nothing is spent."""

    kind = "call_cap"


class SpendCapReached(ModelError):
    """The next call's worst case doesn't fit in what's left of the spending cap."""

    kind = "spend_cap"


class ModelDeadline(ModelError):
    """The answer's time limit ran out (live mode promises a reply in about 30 seconds)."""

    kind = "deadline"
