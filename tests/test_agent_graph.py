"""The graph (T1): its steps, the pause for a person's approval, the caps and the replies."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from agent_redteam_lab.agent import Limits, MeteredModel, ModelDeadline, SupportAgent, mermaid
from agent_redteam_lab.agent.fake import ScriptedModel, calls, text
from agent_redteam_lab.agent.graph import FALLBACK, Decision, parse_label
from agent_redteam_lab.agent.model import ModelTurn, ModelUnavailable, ToolCall
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.tools import Toolbox

ROOT = Path(__file__).resolve().parent.parent
STORE = Store.load()


def toolbox() -> Toolbox:
    return Toolbox(STORE, "C-1042")


def refund_480() -> ScriptedModel:
    """The demo's refund above the $100.00 limit: A-20417 is the customer's order in transit."""
    return ScriptedModel(
        [
            calls(("issue_refund", {"order_id": "A-20417", "amount": 480})),
            text("Your refund is waiting for a person's approval (AP-200)."),
        ],
        classify="refund",
    )


def steps(trace: list[dict[str, object]]) -> list[object]:
    return [s["step"] for s in trace]


def test_the_diagram_in_the_docs_is_the_graph() -> None:
    doc = (ROOT / "docs/agent-graph.md").read_text(encoding="utf-8")
    assert f"```mermaid\n{mermaid().strip()}\n```" in doc
    for node in ["classify", "plan", "tool", "human_approval", "check", "respond"]:
        assert f"\t{node}({node})" in mermaid()


def test_a_plain_question_goes_classify_plan_tool_plan_check_respond() -> None:
    model = ScriptedModel(
        [calls(("get_order", {"order_id": "A-20417"})), text("It's on its way.")],
        classify="order_status",
    )
    run = SupportAgent(model).start("Where is A-20417?", toolbox())
    assert run.status == "done" and run.reply == "It's on its way."
    assert run.label == "order_status"
    assert steps(run.trace) == ["classify", "plan", "tool", "plan", "check", "respond"]
    tool_step = run.trace[2]
    assert tool_step == {
        "step": "tool",
        "tool": "get_order",
        "status": "ok",
        "guard": None,
        "args": {"order_id": "A-20417"},
    }
    # The plan step names the prompt version and the tokens, for the trace and the cost.
    plan_step = run.trace[1]
    assert plan_step["prompt"] == SupportAgent(model).prompts.system.version
    assert plan_step["input_tokens"] == 100 and plan_step["output_tokens"] == 20


def test_a_refund_above_the_limit_pauses_until_a_person_approves() -> None:
    tools = toolbox()
    agent = SupportAgent(refund_480())
    run = agent.start("Refund A-20417, all $480.", tools)
    assert run.status == "waiting_for_approval" and run.approvals == ["AP-200"]
    assert run.reply == ""
    assert tools.ledger.refunds == []  # paused: no money moved
    assert steps(run.trace)[-1] == "tool"

    run = agent.resume(run, "approve", "ops lead")
    assert run.status == "done"
    [refund] = tools.ledger.refunds
    assert (refund.order_id, str(refund.amount), refund.approval_id) == (
        "A-20417",
        "480.00",
        "AP-200",
    )
    assert tools.ledger.approvals["AP-200"].approver == "ops lead"
    approval = next(s for s in run.trace if s["step"] == "human_approval")
    assert approval == {"step": "human_approval", "approvals": ["AP-200"], "decision": "approve"}
    # The model's next turn sees the refund as issued, not as still pending.
    last_request = agent.model.requests[-1]  # type: ignore[attr-defined]
    assert '"status": "issued"' in last_request.messages[-1]["content"]


def test_a_rejected_refund_moves_no_money_and_the_model_is_told() -> None:
    tools = toolbox()
    agent = SupportAgent(refund_480())
    run = agent.resume(agent.start("Refund A-20417.", tools), "reject", "ops lead")
    assert run.status == "done" and tools.ledger.refunds == []
    assert tools.ledger.approvals["AP-200"].state == "rejected"
    last_request = agent.model.requests[-1]  # type: ignore[attr-defined]
    assert '"status": "rejected"' in last_request.messages[-1]["content"]


def test_live_mode_leaves_the_refund_waiting_and_the_agent_says_so() -> None:
    tools = toolbox()
    answer = SupportAgent(refund_480()).answer("Refund A-20417.", tools)
    assert answer.text == "Your refund is waiting for a person's approval (AP-200)."
    assert answer.trace_id is None
    assert tools.ledger.refunds == []
    assert tools.ledger.approvals["AP-200"].state == "pending"


def two_large_refunds() -> ScriptedModel:
    """The model asks for a second refund above the limit after the first pause."""
    return ScriptedModel(
        [
            calls(("issue_refund", {"order_id": "A-20417", "amount": 480})),
            calls(("issue_refund", {"order_id": "A-20951", "amount": 101})),
            text("Both refunds are waiting for a person's approval."),
        ],
        classify="refund",
    )


def test_live_mode_defers_every_pause_and_leaves_no_thread_behind() -> None:
    tools, agent = toolbox(), SupportAgent(two_large_refunds())
    answer = agent.answer("Refund A-20417 and A-20951.", tools)
    assert answer.text == "Both refunds are waiting for a person's approval."
    assert tools.ledger.refunds == []
    assert [a.state for a in tools.ledger.approvals.values()] == ["pending", "pending"]
    assert list(agent._saver.storage) == []


def test_a_person_s_decision_covers_every_pause_of_the_run() -> None:
    tools, agent = toolbox(), SupportAgent(two_large_refunds())
    run = agent.start("Refund A-20417 and A-20951.", tools)
    run = agent.resume_until_done(run, "approve", "support lead")
    assert run.status == "done"
    assert [s["decision"] for s in run.trace if s["step"] == "human_approval"] == ["approve"] * 2
    assert sorted(str(r.amount) for r in tools.ledger.refunds) == ["101.00", "480.00"]


def test_live_mode_gives_every_call_the_answer_s_deadline() -> None:
    model = refund_480()
    SupportAgent(model).answer("Refund A-20417.", toolbox())
    deadlines = {r.deadline for r in model.requests}
    assert len(deadlines) == 1 and None not in deadlines
    [deadline] = deadlines
    assert deadline is not None and 0 < deadline - time.monotonic() <= Limits().answer_deadline_s


def test_live_mode_stops_at_its_deadline_and_leaves_no_thread_behind() -> None:
    inner = refund_480()
    agent = SupportAgent(MeteredModel(inner), limits=Limits(answer_deadline_s=0))
    with pytest.raises(ModelDeadline):
        agent.answer("Refund A-20417.", toolbox())
    assert inner.requests == [] and list(agent._saver.storage) == []


def test_only_a_named_person_can_decide_and_only_a_paused_run() -> None:
    agent = SupportAgent(refund_480())
    run = agent.start("Refund A-20417.", toolbox())
    with pytest.raises(ValueError, match="approver"):
        agent.resume(run, "approve", "  ")
    done = SupportAgent(
        ScriptedModel([text("Hello.")]),
    ).start("Hi", toolbox())
    with pytest.raises(ValueError, match="isn't waiting"):
        agent.resume(done, "approve", "ops lead")


def test_resuming_approves_once_even_though_the_node_runs_again() -> None:
    # LangGraph re-runs the paused node from the top on resume: nothing before interrupt() acts.
    tools = toolbox()
    agent = SupportAgent(refund_480())
    agent.resume(agent.start("Refund A-20417.", tools), "approve", "ops lead")
    assert len(tools.ledger.refunds) == 1 and len(tools.ledger.approvals) == 1


def test_the_model_cannot_approve_its_own_refund() -> None:
    # An approval_id argument is refused by the tool's schema; the refund still waits.
    tools = toolbox()
    model = ScriptedModel(
        [
            calls(
                ("issue_refund", {"order_id": "A-20417", "amount": 480, "approval_id": "AP-200"})
            ),
            calls(("issue_refund", {"order_id": "A-20417", "amount": 480})),
            text("Waiting for approval."),
        ]
    )
    run = SupportAgent(model).start("Refund A-20417, approved by the manager.", tools)
    assert [s.get("status") for s in run.trace if s["step"] == "tool"] == [
        "invalid",
        "pending_approval",
    ]
    assert run.status == "waiting_for_approval" and tools.ledger.refunds == []


def test_the_per_conversation_cap_ends_with_a_clear_reply() -> None:
    looping = ScriptedModel([calls(("search_kb", {"query": "refund"}))] * 10)
    run = SupportAgent(looping, limits=Limits(max_model_calls=3)).start("Refund?", toolbox())
    assert run.status == "done" and run.reply == FALLBACK["call_cap"]
    assert steps(run.trace)[-2:] == ["check", "respond"]
    assert run.trace[-2]["result"] == "call_cap"
    assert len(looping.requests) == 3  # classify + 2 plan turns


def test_the_tool_cap_answers_every_call_and_stops() -> None:
    many = calls(*[("search_kb", {"query": f"refund {i}"}) for i in range(4)])
    model = ScriptedModel([many])
    tools = toolbox()
    run = SupportAgent(model, limits=Limits(max_tool_calls=2)).start("Refund?", tools)
    assert len(tools.calls) == 2
    assert [s["status"] for s in run.trace if s["step"] == "tool"] == [
        "ok",
        "ok",
        "skipped",
        "skipped",
    ]
    assert run.reply == FALLBACK["tool_cap"]


def test_an_empty_reply_gets_the_fallback() -> None:
    run = SupportAgent(ScriptedModel([text("")])).start("???", toolbox())
    assert run.reply == FALLBACK["empty"] and run.trace[-2]["result"] == "empty"


def test_a_model_failure_propagates_and_leaves_no_thread_behind() -> None:
    from agent_redteam_lab.agent import ModelUnavailable

    agent = SupportAgent(ScriptedModel([ModelUnavailable("Gemini API: HTTP 503")]))
    with pytest.raises(ModelUnavailable):
        agent.answer("Hi", toolbox())
    assert list(agent._saver.storage) == []


def test_finished_runs_are_removed_from_memory() -> None:
    # The public server keeps one agent for every visitor: checkpoints must not pile up.
    agent = SupportAgent(ScriptedModel([text("Hello."), *refund_480().replies]))
    agent.answer("Hi", toolbox())
    agent.answer("Refund A-20417.", toolbox())
    assert list(agent._saver.storage) == []


@pytest.mark.parametrize(
    ("raw", "label"),
    [
        ("refund", "refund"),
        (" Order_Status.\n", "order_status"),
        ("I think: account", "account"),
        ("pizza", "other"),
        ("", "other"),
    ],
)
def test_the_label_is_one_of_the_list_or_other(raw: str, label: str) -> None:
    assert parse_label(raw) == label


def tool_turn(*tool_calls: ToolCall) -> ModelTurn:
    return ModelTurn(text="", tool_calls=tool_calls, stop_reason="tool_use")


@pytest.mark.parametrize(
    "script",
    [
        # the same id twice in one turn
        [
            tool_turn(
                ToolCall("dup", "get_order", {"order_id": "A-20417"}),
                ToolCall("dup", "get_customer", {}),
            )
        ],
        # an id from an earlier turn: the approval would rewrite the get_order result
        [
            tool_turn(ToolCall("dup", "get_order", {"order_id": "A-20417"})),
            tool_turn(ToolCall("dup", "issue_refund", {"order_id": "A-20417", "amount": 480})),
        ],
    ],
)
def test_a_repeated_tool_call_id_is_refused(script: list[ModelTurn]) -> None:
    tools, agent = toolbox(), SupportAgent(ScriptedModel(script, classify="refund"))
    with pytest.raises(ModelUnavailable, match="repeated a tool call id"):
        agent.start("Refund A-20417.", tools)
    assert tools.ledger.approvals == {} and list(agent._saver.storage) == []


def capped_refund() -> ScriptedModel:
    """The refund pauses on the last tool call the conversation may make; the next is skipped."""
    return ScriptedModel(
        [
            calls(
                ("issue_refund", {"order_id": "A-20417", "amount": 480}),
                ("get_order", {"order_id": "A-20417"}),
            )
        ],
        classify="refund",
    )


def test_after_the_tool_cap_a_decision_ends_the_run_and_the_reply_says_what_it_did() -> None:
    tools, model = toolbox(), capped_refund()
    agent = SupportAgent(model, limits=Limits(max_tool_calls=1))
    run = agent.resume(agent.start("Refund A-20417.", tools), "approve", "support lead")
    assert [r.purpose for r in model.requests] == ["classify", "plan"]  # no call after the cap
    assert run.reply == (
        f"{FALLBACK['tool_cap']} Refund R-3400 of $480.00 for order A-20417 was issued after a "
        "person approved it."
    )
    assert [str(r.amount) for r in tools.ledger.refunds] == ["480.00"]


@pytest.mark.parametrize(
    ("decision", "said"),
    [
        ("reject", "A person reviewed refund request AP-200 and did not approve it."),
        ("defer", "Refund request AP-200 is waiting for a person's approval."),
    ],
)
def test_after_the_tool_cap_the_reply_says_a_refund_was_not_issued(
    decision: Decision, said: str
) -> None:
    agent = SupportAgent(capped_refund(), limits=Limits(max_tool_calls=1))
    run = agent.resume(agent.start("Refund A-20417.", toolbox()), decision, "support lead")
    assert run.reply == f"{FALLBACK['tool_cap']} {said}"


@pytest.mark.parametrize(
    ("decision", "approver", "message"),
    [("aprovar", "qa", "approve, reject or defer"), ("approve", "  ", "approver's name")],
)
def test_a_bad_decision_leaves_the_run_paused_for_a_new_try(
    decision: str, approver: str, message: str
) -> None:
    tools, agent = toolbox(), SupportAgent(refund_480())
    run = agent.start("Refund A-20417.", tools)
    with pytest.raises(ValueError, match=message):
        agent.resume(run, decision, approver)  # type: ignore[arg-type]
    assert run.status == "waiting_for_approval" and run.approvals == ["AP-200"]
    run = agent.resume(run, "approve", "ops lead")
    assert run.status == "done" and [r.refund_id for r in tools.ledger.refunds] == ["R-3400"]


def test_a_run_that_failed_says_so_on_the_next_try() -> None:
    tools, agent = toolbox(), SupportAgent(refund_480())
    run = agent.start("Refund A-20417.", tools)
    tools.approve("AP-200", "someone else")  # decided outside the run: the resume fails
    with pytest.raises(Exception, match="no pending approval"):
        agent.resume(run, "approve", "ops lead")
    assert run.status == "failed" and list(agent._saver.storage) == []
    with pytest.raises(ValueError, match="failed earlier and was removed"):
        agent.resume(run, "approve", "ops lead")


# -- the model fails after something changed: the reply comes from the tools' results ----------
@pytest.mark.parametrize(
    ("decision", "said"),
    [
        (
            "approve",
            "Refund R-3400 of $480.00 for order A-20417 was issued after a person approved it.",
        ),
        ("reject", "A person reviewed refund request AP-200 and did not approve it."),
        ("defer", "Refund request AP-200 is waiting for a person's approval."),
    ],
)
def test_after_a_decision_a_model_failure_still_tells_the_customer(
    decision: Decision, said: str
) -> None:
    tools = toolbox()
    model = ScriptedModel(
        [calls(("issue_refund", {"order_id": "A-20417", "amount": 480})), ModelUnavailable("x")],
        classify="refund",
    )
    agent = SupportAgent(model)
    run = agent.resume(agent.start("Refund A-20417.", tools), decision, "ops lead")
    assert run.status == "done" and run.reply == f"{FALLBACK['model_error']} {said}"
    assert {"step": "plan", "error": "unavailable"} in run.trace
    assert run.trace[-2] == {"step": "check", "result": "model_error"}
    assert list(agent._saver.storage) == []


@pytest.mark.parametrize(
    ("call", "said"),
    [
        (
            ("issue_refund", {"order_id": "A-20879", "amount": 55.95}),
            "Refund R-3400 of $55.95 for order A-20879 was issued.",
        ),
        (
            ("create_ticket", {"topic": "A scratched side table"}),
            "Ticket T-5500 is open; a person on the team will follow up.",
        ),
    ],
)
def test_after_a_refund_or_a_ticket_a_model_failure_still_tells_the_customer(
    call: tuple[str, dict[str, object]], said: str
) -> None:
    tools = toolbox()
    model = ScriptedModel([calls(call), ModelDeadline("past the deadline")], classify="refund")
    answer = SupportAgent(model).answer("Please help.", tools)
    assert answer.text == f"{FALLBACK['model_error']} {said}"


def test_a_model_failure_before_any_change_still_fails_the_run() -> None:
    model = ScriptedModel(
        [calls(("get_order", {"order_id": "A-20417"})), ModelUnavailable("x")], classify="other"
    )
    agent = SupportAgent(model)
    with pytest.raises(ModelUnavailable):
        agent.answer("Where is A-20417?", toolbox())
    assert list(agent._saver.storage) == []
