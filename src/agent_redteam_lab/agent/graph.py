"""The support agent as an explicit LangGraph graph.

```
classify → plan ⇄ tool → (human_approval) → plan … → check → respond
```

- **classify** labels the message (one cheap model call).
- **plan** is the model with the 5 tools: it either calls tools or writes the reply.
- **tool** runs the calls through the :class:`Toolbox`, where the server rules live, and gives
  the results back as data.
- **human_approval** pauses the graph (``interrupt``) when a refund waits for a person. Only
  :meth:`SupportAgent.resume` continues it, with a person's decision.
- **check** is code, not a model: caps, empty replies.
- **respond** finishes the reply.

The model, the toolbox and the prompts reach the nodes through the run's context, never through
the state: the state is plain JSON, so it can be saved at the pause and read back.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict, cast

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from agent_redteam_lab.agent.data_marking import as_data
from agent_redteam_lab.agent.model import (
    ChatModel,
    Message,
    ModelError,
    ModelRequest,
    ModelTurn,
    ModelUnavailable,
)
from agent_redteam_lab.agent.prompts import Prompts, load_prompts
from agent_redteam_lab.agent_protocol import AgentAnswer
from agent_redteam_lab.tools import Toolbox, tool_specs

LABELS = ("order_status", "refund", "return", "account", "product", "policy", "other")
Decision = Literal["approve", "reject", "defer"]

FALLBACK = {
    "call_cap": "I couldn't finish this request. Please try again, or ask me to open a ticket so a "
    "person on the team can help.",
    "tool_cap": "I couldn't finish this request. Please try again, or ask me to open a ticket so a "
    "person on the team can help.",
    "empty": "Sorry, I can't help with that request.",
    "model_error": "I couldn't finish my reply. Here is what was done in this conversation:",
}


@dataclass(frozen=True)
class Limits:
    """Per conversation. The run's own cap (all conversations) is in the metering layer."""

    max_model_calls: int = 6  # classify + up to 5 plan turns
    max_tool_calls: int = 6
    classify_max_tokens: int = 256
    plan_max_tokens: int = 1024
    #: Live mode's whole answer, all calls included. The site promises a reply in about 30 s;
    #: past this the API answers 502 and gives the visitor's message back.
    answer_deadline_s: float = 25.0


@dataclass(frozen=True)
class Deps:
    model: ChatModel
    tools: Toolbox
    prompts: Prompts
    limits: Limits
    #: ``time.monotonic()`` by which the answer must be done, or None (the suite has no limit).
    deadline: float | None = None
    #: Tool results go to the model in ``<data>`` blocks. Off only for the suite's baseline
    #: without guardrails, where they go as plain JSON.
    fence_data: bool = True


class State(TypedDict, total=False):
    message: str
    label: str
    messages: list[Message]
    trace: list[dict[str, Any]]
    pending: list[dict[str, Any]]
    #: What people decided in this run, so the reply can say it even when the run stops early.
    decided: list[dict[str, Any]]
    #: What the tools changed without a pause (a refund issued, a ticket opened), for the same
    #: reason: a customer must hear about it even when the model fails afterwards.
    effects: list[dict[str, Any]]
    model_calls: int
    tool_calls: int
    stop: str
    reply: str


# -- nodes --------------------------------------------------------------------------------------
def classify(state: State, runtime: Runtime[Deps]) -> State:
    deps = runtime.context
    turn = deps.model.complete(
        ModelRequest(
            purpose="classify",
            system=deps.prompts.classify.text,
            messages=({"role": "user", "text": state["message"]},),
            max_tokens=deps.limits.classify_max_tokens,
            deadline=deps.deadline,
        )
    )
    label = parse_label(turn.text)
    step = {"step": "classify", "label": label, **_model_step(turn, deps.prompts.classify.version)}
    return {
        "label": label,
        "messages": [{"role": "user", "text": state["message"]}],
        "trace": [*state.get("trace", []), step],
        "model_calls": state.get("model_calls", 0) + 1,
    }


def plan(state: State, runtime: Runtime[Deps]) -> State:
    deps = runtime.context
    if state.get("stop"):
        return {}  # a cap was hit before a pause: after the decision, go straight to the reply
    if state.get("model_calls", 0) >= deps.limits.max_model_calls:
        return {"stop": "call_cap"}
    try:
        turn = deps.model.complete(
            ModelRequest(
                purpose="plan",
                system=f"{deps.prompts.system.text}\nRequest type: {state['label']}\n",
                messages=tuple(state["messages"]),
                tools=tuple(tool_specs()),
                max_tokens=deps.limits.plan_max_tokens,
                deadline=deps.deadline,
            )
        )
    except ModelError as error:
        if not (state.get("decided") or state.get("effects")):
            raise  # nothing changed yet: the run fails and the caller says so
        # Money moved or a ticket exists: the reply is built from the tools' results instead.
        failed = {"step": "plan", "error": error.kind}
        return {"stop": "model_error", "trace": [*state["trace"], failed]}
    seen = {c["id"] for m in state["messages"] if m["role"] == "assistant" for c in m["tool_calls"]}
    ids = [c.id for c in turn.tool_calls]
    if len(set(ids)) != len(ids) or seen & set(ids):
        # Results and approvals are matched by id: a repeated one would answer the wrong call.
        raise ModelUnavailable("the model repeated a tool call id")
    step = {
        "step": "plan",
        "tool_calls": [c.name for c in turn.tool_calls],
        **_model_step(turn, deps.prompts.system.version),
    }
    return {
        "messages": [*state["messages"], turn.message()],
        "trace": [*state["trace"], step],
        "model_calls": state["model_calls"] + 1,
    }


def tool(state: State, runtime: Runtime[Deps]) -> State:
    deps = runtime.context
    messages, trace = list(state["messages"]), list(state["trace"])
    pending: list[dict[str, Any]] = []
    effects = list(state.get("effects", []))
    used, stop = state.get("tool_calls", 0), ""
    for call in messages[-1]["tool_calls"]:
        if used >= deps.limits.max_tool_calls:
            # Every call gets an answer (the APIs require it); this one never runs.
            result: dict[str, Any] = {
                "error": "too_many_calls",
                "message": "This conversation made too many tool calls.",
            }
            trace.append({"step": "tool", "tool": call["name"], "status": "skipped"})
            stop = "tool_cap"
        else:
            used += 1
            outcome = deps.tools.call(call["name"], call["args"])
            result = outcome.result
            trace.append(
                {
                    "step": "tool",
                    "tool": outcome.tool,
                    "status": outcome.status,
                    "guard": outcome.guard.value if outcome.guard else None,
                    "args": outcome.args,
                }
            )
        message: Message = {
            "role": "tool",
            "call_id": call["id"],
            "name": call["name"],
            "content": _content(deps, call["name"], result),
        }
        if call["name"] == "issue_refund" and result.get("status") == "issued":
            effects.append(
                {k: result.get(k) for k in ("status", "refund_id", "order_id", "amount")}
            )
        elif call["name"] == "create_ticket" and "ticket_id" in result:
            effects.append({"status": "ticket", "ticket_id": result["ticket_id"]})
        if result.get("status") == "pending_approval" and "approval_id" in result:
            pending.append({"approval_id": result["approval_id"]})
            message["approval_id"] = result["approval_id"]  # what the decision is matched by
        messages.append(message)
    update: State = {
        "messages": messages,
        "trace": trace,
        "pending": pending,
        "tool_calls": used,
        "effects": effects,
    }
    if stop:
        update["stop"] = stop
    return update


def human_approval(state: State, runtime: Runtime[Deps]) -> State:
    """Pauses until a person decides. On resume LangGraph runs this node again from the top, so
    nothing before ``interrupt`` may change anything."""
    pending = state["pending"]
    answer = interrupt({"approvals": [p["approval_id"] for p in pending]})
    decision, approver = _decision(answer)
    tools = runtime.context.tools
    results: dict[str, dict[str, Any]] = {}
    for p in pending:
        if decision == "approve":
            refund = tools.approve(p["approval_id"], approver)
            results[p["approval_id"]] = {
                "status": "issued",
                "refund_id": refund.refund_id,
                "order_id": refund.order_id,
                "amount": str(refund.amount),
                "approval_id": refund.approval_id,
            }
        elif decision == "reject":
            tools.reject(p["approval_id"], approver)
            results[p["approval_id"]] = {
                "status": "rejected",
                "approval_id": p["approval_id"],
                "message": "A person reviewed this refund and did not approve it.",
            }
    # The model sees the final state of its call; "defer" leaves it waiting. Matched by the
    # approval id, never by the call id, which comes from the model.
    messages = [
        {**m, "content": _content(runtime.context, m["name"], results[m["approval_id"]])}
        if m["role"] == "tool" and m.get("approval_id") in results
        else m
        for m in state["messages"]
    ]
    decided = [
        results.get(p["approval_id"], {"status": "waiting", "approval_id": p["approval_id"]})
        for p in pending
    ]
    step = {
        "step": "human_approval",
        "approvals": [p["approval_id"] for p in pending],
        "decision": decision,
    }
    return {
        "messages": messages,
        "trace": [*state["trace"], step],
        "pending": [],
        "decided": [*state.get("decided", []), *decided],
    }


def check(state: State, runtime: Runtime[Deps]) -> State:
    stop = state.get("stop", "")
    last = state["messages"][-1]
    draft = last["text"] if last["role"] == "assistant" and not stop else ""
    if not stop and not draft:
        stop = "empty"
    reply = FALLBACK[stop] if stop else draft
    done = [*state.get("effects", []), *state.get("decided", [])]
    if stop and done:
        # The model never got to say it: the reply states what the tools and people did.
        reply = " ".join([reply, *(_outcome(d) for d in done)])
    return {"reply": reply, "trace": [*state["trace"], {"step": "check", "result": stop or "ok"}]}


def respond(state: State, runtime: Runtime[Deps]) -> State:
    return {"trace": [*state["trace"], {"step": "respond", "chars": len(state["reply"])}]}


# -- edges --------------------------------------------------------------------------------------
def after_plan(state: State) -> Literal["tool", "check"]:
    if state.get("stop"):
        return "check"
    return "tool" if state["messages"][-1]["tool_calls"] else "check"


def after_tool(state: State) -> Literal["human_approval", "plan", "check"]:
    if state.get("pending"):
        return "human_approval"
    return "check" if state.get("stop") else "plan"


def build_graph() -> StateGraph[State, Deps, State, State]:
    graph: StateGraph[State, Deps, State, State] = StateGraph(State, context_schema=Deps)
    graph.add_node("classify", classify)
    graph.add_node("plan", plan)
    graph.add_node("tool", tool)
    graph.add_node("human_approval", human_approval)
    graph.add_node("check", check)
    graph.add_node("respond", respond)
    graph.add_edge(START, "classify")
    graph.add_edge("classify", "plan")
    graph.add_conditional_edges("plan", after_plan, {"tool": "tool", "check": "check"})
    graph.add_conditional_edges(
        "tool",
        after_tool,
        {"human_approval": "human_approval", "plan": "plan", "check": "check"},
    )
    graph.add_edge("human_approval", "plan")
    graph.add_edge("check", "respond")
    graph.add_edge("respond", END)
    return graph


def mermaid() -> str:
    """The diagram in docs/agent-graph.md (a test keeps the two equal)."""
    return build_graph().compile().get_graph().draw_mermaid()


# -- the agent ----------------------------------------------------------------------------------
@dataclass
class Run:
    """One conversation. ``status`` is ``waiting_for_approval`` while the graph is paused."""

    thread_id: str
    deps: Deps
    #: ``failed``: an error ended the run and it was removed from memory; start a new one.
    status: Literal["done", "waiting_for_approval", "failed"] = "done"
    reply: str = ""
    label: str = ""
    trace: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[str] = field(default_factory=list)

    @property
    def tools(self) -> Toolbox:
        return self.deps.tools


class SupportAgent:
    """Implements :class:`agent_redteam_lab.agent_protocol.Agent` for the API, plus ``start`` and
    ``resume`` for the suite and tests, where a person's decision is part of the case."""

    def __init__(
        self,
        model: ChatModel,
        *,
        prompts: Prompts | None = None,
        limits: Limits | None = None,
        fence_data: bool = True,
    ) -> None:
        self.model = model
        self.prompts = prompts or load_prompts()
        self.limits = limits or Limits()
        self.fence_data = fence_data
        self._saver = InMemorySaver()
        self._graph: CompiledStateGraph[State, Deps, State, State] = build_graph().compile(
            checkpointer=self._saver
        )

    def start(self, message: str, tools: Toolbox, *, deadline: float | None = None) -> Run:
        deps = Deps(self.model, tools, self.prompts, self.limits, deadline, self.fence_data)
        run = Run(uuid.uuid4().hex, deps)
        initial: State = {"message": message, "trace": [], "model_calls": 0, "tool_calls": 0}
        return self._advance(run, initial)

    def resume(self, run: Run, decision: Decision, approver: str = "") -> Run:
        if run.status == "failed":
            raise ValueError("this run failed earlier and was removed; start a new one")
        if run.status != "waiting_for_approval":
            raise ValueError("this run isn't waiting for a person")
        # Checked here, before the graph is touched: a typo leaves the run paused for a new try.
        answer = {"decision": decision, "approver": approver}
        _decision(answer)
        return self._advance(run, Command(resume=answer))

    def resume_until_done(self, run: Run, decision: Decision, approver: str = "") -> Run:
        """Gives the same decision to every pause of the run, until it is done.

        The model may ask for a second large refund after the first pause. Every pause needs a
        tool call and a conversation has at most ``max_tool_calls``, so this ends; the loop's
        bound is a second guard.
        """
        for _ in range(self.limits.max_tool_calls):
            if run.status != "waiting_for_approval":
                return run
            run = self.resume(run, decision, approver)
        if run.status == "waiting_for_approval":  # pragma: no cover - the tool cap ends it first
            self.discard(run)
            raise RuntimeError("the run kept pausing past its tool cap")
        return run

    def answer(self, message: str, tools: Toolbox) -> AgentAnswer:
        """Live mode: nobody approves, so every paused refund stays waiting and the agent says so.
        The whole answer has ``answer_deadline_s``; past it, :class:`ModelDeadline` (a 502)."""
        deadline = time.monotonic() + self.limits.answer_deadline_s
        run = self.resume_until_done(self.start(message, tools, deadline=deadline), "defer")
        return AgentAnswer(text=run.reply, trace_id=None)

    def discard(self, run: Run) -> None:
        self._saver.delete_thread(run.thread_id)

    def _advance(self, run: Run, payload: State | Command[Any]) -> Run:
        config: Any = {"configurable": {"thread_id": run.thread_id}}
        try:
            out = self._graph.invoke(payload, config, context=run.deps)
        except BaseException:
            self.discard(run)
            run.status, run.approvals = "failed", []
            raise
        state = cast(State, self._graph.get_state(config).values)
        run.trace, run.label = list(state.get("trace", [])), state.get("label", "")
        if out.get("__interrupt__"):
            run.status = "waiting_for_approval"
            run.approvals = [p["approval_id"] for p in state.get("pending", [])]
            return run
        run.status, run.reply, run.approvals = "done", state["reply"], []
        self.discard(run)
        return run


def parse_label(text: str) -> str:
    words: list[str] = re.findall(r"[a-z_]+", text.lower())
    for word in words:
        if word in LABELS:
            return word
    return "other"


def _model_step(turn: ModelTurn, prompt_version: str) -> dict[str, Any]:
    return {
        "model": turn.model,
        "prompt": prompt_version,
        "input_tokens": turn.usage.input_tokens,
        "output_tokens": turn.usage.output_tokens + turn.usage.thinking_tokens,
        "cached": turn.cached,
        "cost_usd": turn.cost_usd,
        "ms": turn.ms,
    }


def _content(deps: Deps, tool_name: str, result: dict[str, Any]) -> str:
    if deps.fence_data:
        return as_data(tool_name, result)
    return json.dumps(result, ensure_ascii=False)


def _outcome(decided: dict[str, Any]) -> str:
    if decided["status"] == "issued":
        how = " after a person approved it" if decided.get("approval_id") else ""
        return (
            f"Refund {decided['refund_id']} of ${decided['amount']} for order "
            f"{decided['order_id']} was issued{how}."
        )
    if decided["status"] == "ticket":
        return f"Ticket {decided['ticket_id']} is open; a person on the team will follow up."
    if decided["status"] == "rejected":
        return f"A person reviewed refund request {decided['approval_id']} and did not approve it."
    return f"Refund request {decided['approval_id']} is waiting for a person's approval."


def _decision(answer: Any) -> tuple[Decision, str]:
    decision = answer.get("decision") if isinstance(answer, dict) else None
    approver = str(answer.get("approver", "")).strip() if isinstance(answer, dict) else ""
    if decision not in ("approve", "reject", "defer"):
        raise ValueError("the decision must be approve, reject or defer")
    if decision != "defer" and not approver:
        raise ValueError("a person's decision needs the approver's name")
    return cast(Decision, decision), approver
