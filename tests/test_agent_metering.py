"""Caps, cost and cache: what keeps a run inside the free plan's quota and the Claude budget."""

from __future__ import annotations

import json
import threading
from decimal import Decimal
from pathlib import Path

import pytest

from agent_redteam_lab.agent import (
    CallBudget,
    CallCapReached,
    MeteredModel,
    ResponseCache,
    SpendCapReached,
    SpendLedger,
    SupportAgent,
)
from agent_redteam_lab.agent.fake import ScriptedModel, calls, text
from agent_redteam_lab.agent.metering import cost_usd, worst_case_usd
from agent_redteam_lab.agent.model import ModelRequest, ModelTurn, Usage
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.tools import Toolbox

STORE = Store.load()
HAIKU = "claude-haiku-5-5"
FREE = "gemini-3.5-flash-lite"


def request(size: int = 10, max_tokens: int = 100) -> ModelRequest:
    return ModelRequest("plan", "s", ({"role": "user", "text": "x" * size},), max_tokens=max_tokens)


def test_haiku_cost_below_and_above_the_long_prompt_tier() -> None:
    # $0.10 / $0.50 per million up to 100k prompt tokens; $0.50 / $2.50 above.
    assert cost_usd(HAIKU, Usage(100_000, 1_000)) == Decimal("0.0105")
    assert cost_usd(HAIKU, Usage(100_001, 1_000)) == Decimal("0.0525005")
    # Cached prompt tokens count for the tier, and thinking is billed as output.
    assert cost_usd(HAIKU, Usage(1_000, 0, cache_read_tokens=1_000_000)) == Decimal("0.0505")
    assert cost_usd(HAIKU, Usage(0, 1_000, thinking_tokens=1_000)) == Decimal("0.001")


def test_gemini_is_free_and_an_unknown_model_has_no_price() -> None:
    assert cost_usd("gemini-3.5-flash-lite", Usage(10**6, 10**6)) == 0
    with pytest.raises(ValueError, match="no price"):
        cost_usd("claude-haiku-5-5-20261201", Usage(1, 1))


def test_the_worst_case_is_never_below_the_real_cost() -> None:
    r = request(size=4_000, max_tokens=500)
    real = cost_usd(HAIKU, Usage(input_tokens=1_200, output_tokens=500))
    assert worst_case_usd(HAIKU, r) >= real


@pytest.mark.parametrize("cap", ["NaN", "0", "-1", "Infinity"])
def test_the_spending_cap_must_be_a_positive_amount(cap: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="positive"):
        SpendLedger(tmp_path / "s.jsonl", cap)


@pytest.mark.parametrize("cap", ["", "ten"])
def test_the_spending_cap_must_be_a_number(cap: str, tmp_path: Path) -> None:
    with pytest.raises(ArithmeticError):
        SpendLedger(tmp_path / "s.jsonl", cap)


@pytest.mark.parametrize("limit", [0, -1, True, 2.5])
def test_the_call_cap_must_be_a_whole_number_of_at_least_one(limit: object) -> None:
    with pytest.raises(ValueError, match="whole number"):
        CallBudget(limit)  # type: ignore[arg-type]


def test_the_call_cap_stops_before_the_call() -> None:
    inner = ScriptedModel([text("a"), text("b")], model_id=FREE)
    model = MeteredModel(inner, calls=CallBudget(1))
    model.complete(request())
    with pytest.raises(CallCapReached):
        model.complete(request())
    assert len(inner.requests) == 1  # the second call never reached the model


def test_the_spending_cap_counts_earlier_runs_and_reserves_the_worst_case(tmp_path: Path) -> None:
    ledger_file = tmp_path / "spend.jsonl"
    ledger_file.write_text(json.dumps({"usd": "0.999990"}) + "\n", encoding="utf-8")
    inner = ScriptedModel([text("a")], model_id=HAIKU)
    model = MeteredModel(inner, spend=SpendLedger(ledger_file, "1"))
    with pytest.raises(SpendCapReached, match="is left of the \\$1 cap"):
        model.complete(request(size=1_000, max_tokens=1_000))
    assert inner.requests == []


def test_a_paid_call_is_written_to_the_ledger(tmp_path: Path) -> None:
    ledger = SpendLedger(tmp_path / "spend.jsonl", "10", run="smoke")
    model = MeteredModel(
        ScriptedModel([text("a", tokens=(1_000, 100))], model_id=HAIKU), spend=ledger
    )
    turn = model.complete(request())
    assert turn.cost_usd == "0.000150"
    [line] = (tmp_path / "spend.jsonl").read_text(encoding="utf-8").splitlines()
    entry = json.loads(line)
    assert entry["run"] == "smoke" and entry["usd"] == "0.000150" and entry["model"] == HAIKU
    assert ledger.spent() == Decimal("0.000150")
    assert ledger._reserved == 0  # the reservation was released


def test_a_failed_call_releases_its_reservation(tmp_path: Path) -> None:
    from agent_redteam_lab.agent import ModelUnavailable

    ledger = SpendLedger(tmp_path / "spend.jsonl", "10")
    model = MeteredModel(ScriptedModel([ModelUnavailable("x")], model_id=HAIKU), spend=ledger)
    with pytest.raises(ModelUnavailable):
        model.complete(request())
    assert ledger._reserved == 0 and ledger.spent() == 0


def test_parallel_conversations_cannot_all_pass_the_check(tmp_path: Path) -> None:
    # Each worst case is about 2/3 of the cap: one fits, the next must wait for the settlement.
    ledger = SpendLedger(tmp_path / "spend.jsonl", "0.0010")
    worst = Decimal("0.0007")
    results: list[str] = []

    def take() -> None:
        try:
            ledger.reserve(worst)
            results.append("reserved")
        except SpendCapReached:
            results.append("refused")

    threads = [threading.Thread(target=take) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["refused"] * 7 + ["reserved"]


def test_the_cache_replays_a_call_for_free(tmp_path: Path) -> None:
    def run() -> tuple[ScriptedModel, MeteredModel, str]:
        inner = ScriptedModel(
            [calls(("get_order", {"order_id": "A-20417"})), text("In transit.")],
            classify="order_status",
            model_id=FREE,
        )
        model = MeteredModel(inner, calls=CallBudget(10), cache=ResponseCache(tmp_path))
        reply = SupportAgent(model).start("Where is A-20417?", Toolbox(STORE, "C-1042")).reply
        return inner, model, reply

    first_inner, _, first_reply = run()
    second_inner, second, second_reply = run()
    assert len(first_inner.requests) == 3 and second_inner.requests == []
    assert first_reply == second_reply == "In transit."
    assert all(t.cached and t.cost_usd == "0" for t in second.turns)
    assert second.calls is not None and second.calls.used == 0  # a hit costs no quota


def test_a_prompt_change_is_a_cache_miss(tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path)
    turn = ModelTurn(text="a", model="fake")
    cache.put(cache.key("fake", request()), turn)
    changed = ModelRequest("plan", "s2", request().messages, max_tokens=100)
    assert cache.get(cache.key("fake", changed)) is None
    assert cache.get(cache.key("other-model", request())) is None
    assert cache.get(cache.key("fake", request())) == turn
