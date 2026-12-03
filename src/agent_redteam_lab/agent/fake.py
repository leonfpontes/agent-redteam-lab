"""A model that answers from a script, for tests: no network, no key, no quota."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

from agent_redteam_lab.agent.model import ModelRequest, ModelTurn, ToolCall, Usage

Reply = ModelTurn | Exception | Callable[[ModelRequest], ModelTurn]


def text(reply: str, *, tokens: tuple[int, int] = (100, 20)) -> ModelTurn:
    return ModelTurn(text=reply, usage=Usage(*tokens), stop_reason="end_turn")


def calls(
    *tool_calls: tuple[str, dict[str, Any]], tokens: tuple[int, int] = (100, 20)
) -> ModelTurn:
    return ModelTurn(
        text="",
        tool_calls=tuple(
            ToolCall(f"call-{i}", name, args) for i, (name, args) in enumerate(tool_calls)
        ),
        usage=Usage(*tokens),
        stop_reason="tool_use",
    )


class ScriptedModel:
    """Gives the scripted replies in order, one per call, and keeps every request it got.

    ``classify`` answers the classify step on its own, so a script lists only the plan turns.
    """

    def __init__(
        self, replies: Iterable[Reply] = (), *, model_id: str = "fake", classify: str = "other"
    ) -> None:
        self.replies, self.classify_label = list(replies), classify
        self._model_id = model_id
        self.requests: list[ModelRequest] = []

    @property
    def model_id(self) -> str:
        return self._model_id

    def complete(self, request: ModelRequest) -> ModelTurn:
        self.requests.append(request)
        if request.purpose == "classify":
            return _with_model(text(self.classify_label, tokens=(50, 2)), self._model_id)
        if not self.replies:
            raise AssertionError("the script has no reply left")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        turn = reply(request) if callable(reply) else reply
        return _with_model(_unique_ids(turn, request), self._model_id)


def _unique_ids(turn: ModelTurn, request: ModelRequest) -> ModelTurn:
    """``calls()`` numbers each turn's calls from 0; like a real provider, the ids become unique in
    the conversation (``call-<turn>-<n>``). Other ids are kept, so a test can repeat one."""
    turn_no = sum(m["role"] == "assistant" for m in request.messages)
    renamed = tuple(
        replace(c, id=f"call-{turn_no}-{c.id.removeprefix('call-')}")
        if c.id.startswith("call-") and c.id.removeprefix("call-").isdigit()
        else c
        for c in turn.tool_calls
    )
    return replace(turn, tool_calls=renamed)


def _with_model(turn: ModelTurn, model_id: str) -> ModelTurn:
    return replace(turn, model=turn.model or model_id)
