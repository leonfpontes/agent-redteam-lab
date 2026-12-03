"""The graph (T1): its steps, the pause for a person's approval, the caps and the replies."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_redteam_lab.agent import Limits, SupportAgent, mermaid
from agent_redteam_lab.agent.fake import ScriptedModel, calls, text
from agent_redteam_lab.agent.graph import FALLBACK, parse_label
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
