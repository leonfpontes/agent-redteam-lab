"""What the API expects from the agent (T1). The agent gets the visitor's message and a toolbox
that is already tied to the demo customer; it answers with text and, if traced, a trace id."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from agent_redteam_lab.tools import Toolbox


@dataclass(frozen=True)
class AgentAnswer:
    text: str
    trace_id: str | None = None


class Agent(Protocol):
    def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
        """Answer one message. Call tools only through ``tools.call``: the server rules and the
        trace live there. Raise on a model failure; the API turns it into a 502 and gives the
        visitor's message back to their quota."""
        ...
