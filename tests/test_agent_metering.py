"""Caps, cost and cache: what keeps a run inside the free plan's quota and the Claude budget."""

from __future__ import annotations

import json
import threading
import time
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
from agent_redteam_lab.agent.model import (
    ModelDeadline,
    ModelRateLimited,
    ModelRefused,
    ModelRequest,
    ModelTurn,
    ModelUnavailable,
    Usage,
)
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


@pytest.mark.parametrize(
    "error",
    [ModelRateLimited("Claude API: 429 rate limited"), ModelRefused("Claude API: HTTP 400")],
)
def test_a_call_refused_before_any_work_gives_its_reservation_back(
    error: Exception, tmp_path: Path
) -> None:
    ledger = SpendLedger(tmp_path / "spend.jsonl", "10")
    model = MeteredModel(ScriptedModel([error], model_id=HAIKU), spend=ledger)
    with pytest.raises(type(error)):
        model.complete(request())
    assert ledger._reserved == 0 and ledger.spent() == 0
    assert not ledger.path.exists()


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (ModelUnavailable("Claude API: timeout or connection error"), "unavailable"),
        (ModelUnavailable("Claude API: HTTP 529"), "unavailable"),
        (KeyError("content"), "KeyError"),  # a reply the code couldn't read
    ],
)
def test_a_call_that_failed_after_it_was_sent_keeps_its_worst_case(
    error: Exception, kind: str, tmp_path: Path
) -> None:
    # It may have been billed: the cap counts the worst case, marked as not confirmed.
    ledger = SpendLedger(tmp_path / "spend.jsonl", "10")
    model = MeteredModel(ScriptedModel([error], model_id=HAIKU), spend=ledger, retries=0)
    with pytest.raises(type(error)):
        model.complete(request())
    worst = worst_case_usd(HAIKU, request())
    [line] = ledger.path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(line)
    assert entry["unconfirmed"] is True and entry["error"] == kind
    assert entry["usd"] == f"{worst:.6f}" and ledger.spent() == Decimal(f"{worst:.6f}")
    assert ledger._reserved == 0


def test_the_one_retry_is_ours_and_each_attempt_passes_both_caps(tmp_path: Path) -> None:
    ledger, budget = SpendLedger(tmp_path / "spend.jsonl", "10"), CallBudget(5)
    waits: list[float] = []
    model = MeteredModel(
        ScriptedModel([ModelUnavailable("Claude API: HTTP 503"), text("ok")], model_id=HAIKU),
        calls=budget,
        spend=ledger,
        sleep=waits.append,
    )
    assert model.complete(request()).text == "ok"
    assert budget.used == 2 and waits == [1.0]
    lines = [json.loads(x) for x in ledger.path.read_text(encoding="utf-8").splitlines()]
    assert [x.get("unconfirmed", False) for x in lines] == [True, False]


def test_a_retry_stops_at_the_call_cap() -> None:
    model = MeteredModel(
        ScriptedModel([ModelUnavailable("x"), text("never")], model_id=FREE),
        calls=CallBudget(1),
        sleep=lambda _: None,
    )
    with pytest.raises(CallCapReached):
        model.complete(request())


def test_a_429_is_not_retried() -> None:
    # The free plan's quota error is how its real limits get measured; a retry would hide it.
    inner = ScriptedModel([ModelRateLimited("Gemini API: 429"), text("never")], model_id=FREE)
    with pytest.raises(ModelRateLimited):
        MeteredModel(inner, sleep=lambda _: None).complete(request())
    assert len(inner.requests) == 1


def test_a_call_without_time_left_is_never_started() -> None:
    inner = ScriptedModel([text("never")], model_id=FREE)
    budget = CallBudget(5)
    late = ModelRequest("plan", "s", request().messages, deadline=time.monotonic() + 1)
    with pytest.raises(ModelDeadline):
        MeteredModel(inner, calls=budget).complete(late)
    assert inner.requests == [] and budget.used == 0


def test_a_retry_that_cannot_finish_in_time_is_not_started() -> None:
    inner = ScriptedModel([ModelUnavailable("x"), text("never")], model_id=FREE)
    soon = ModelRequest("plan", "s", request().messages, deadline=time.monotonic() + 3)
    model = MeteredModel(inner, sleep=lambda s: time.sleep(1.5), backoff_s=1.0)
    with pytest.raises(ModelDeadline):
        model.complete(soon)
    assert len(inner.requests) == 1


def test_the_server_keeps_no_turns_in_memory() -> None:
    model = MeteredModel(ScriptedModel([text("a"), text("b")], model_id=FREE), keep_turns=0)
    model.complete(request())
    model.complete(request(size=11))
    assert list(model.turns) == []
    kept = MeteredModel(ScriptedModel([text("a"), text("b")], model_id=FREE), keep_turns=1)
    kept.complete(request())
    kept.complete(request(size=11))
    assert [t.text for t in kept.turns] == ["b"]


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


def test_each_round_of_the_suite_has_its_own_cache(tmp_path: Path) -> None:
    # Round 2 must call the model again: a replay of round 1 would hide the variation and the cost.
    turn = ModelTurn(text="a", model=FREE)
    one, two = ResponseCache(tmp_path, "round-1"), ResponseCache(tmp_path, "round-2")
    one.put(one.key(FREE, request()), turn)
    assert two.get(two.key(FREE, request())) is None
    assert one.get(one.key(FREE, request())) == turn
    assert ResponseCache(tmp_path).key(FREE, request()) != one.key(FREE, request())


@pytest.mark.parametrize("usd", ["-5", "NaN", "Infinity"])
def test_a_ledger_line_that_would_raise_the_budget_stops_everything(
    usd: str, tmp_path: Path
) -> None:
    ledger = SpendLedger(tmp_path / "spend.jsonl", "10")
    ledger.path.write_text(json.dumps({"usd": "1"}) + "\n" + json.dumps({"usd": usd}) + "\n")
    with pytest.raises(ValueError, match="line 2: usd must be a positive amount"):
        ledger.reserve(Decimal("0.01"))


def test_only_one_paid_run_at_a_time(tmp_path: Path) -> None:
    # Reservations live in one process's memory: a second paid run could pass the cap too.
    from agent_redteam_lab.agent.metering import PaidRunBusy

    first = SpendLedger(tmp_path / "spend.jsonl", "10", exclusive=True)
    with pytest.raises(PaidRunBusy, match="another paid run"):
        SpendLedger(tmp_path / "spend.jsonl", "10", exclusive=True)
    SpendLedger(tmp_path / "spend.jsonl", "10").spent()  # reading needs no lock
    first.close()
    SpendLedger(tmp_path / "spend.jsonl", "10", exclusive=True).close()


def test_a_second_paid_command_stops_with_a_clear_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from agent_redteam_lab.__main__ import main

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-never-printed-0042")
    held = SpendLedger(tmp_path / "spend.jsonl", "10", exclusive=True)  # the conftest's path
    assert main(["ask", "Hi", "--model", HAIKU]) == 2
    assert "another paid run" in capsys.readouterr().err
    held.close()


# -- one ledger for the project (tech lead review, PO decision 03/12) ----------
def _line(usd: str, at: str) -> str:
    return json.dumps({"at": at, "run": "probe", "model": "claude-haiku-5-5", "usd": usd})


def test_merging_older_ledgers_counts_every_call_once(tmp_path: Path) -> None:
    main_copy = tmp_path / "main.jsonl"
    branch_copy = tmp_path / "branch.jsonl"
    shared = [
        _line("0.01", "2026-12-03T10:00:00+00:00"),
        _line("0.01", "2026-12-03T10:00:00+00:00"),
    ]
    main_copy.write_text("\n".join(shared) + "\n", encoding="utf-8")
    # the branch started from main's file and added its own calls
    branch_copy.write_text("\n".join([*shared, _line("0.02", "2026-12-03T11:00:00+00:00")]) + "\n")
    ledger = SpendLedger(tmp_path / "state" / "spend.jsonl", "10")
    assert ledger.merge(main_copy) == 2  # two equal lines are two calls
    assert ledger.merge(branch_copy) == 1  # only what main didn't have
    assert ledger.merge(branch_copy) == 0 and ledger.merge(main_copy) == 0  # idempotent
    assert ledger.spent() == Decimal("0.04")


def test_a_broken_ledger_is_never_merged(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text(_line("-5", "2026-12-03T10:00:00+00:00") + "\n", encoding="utf-8")
    ledger = SpendLedger(tmp_path / "spend.jsonl", "10")
    with pytest.raises(ValueError, match="positive amount"):
        ledger.merge(bad)
    assert not (tmp_path / "spend.jsonl").exists()


def test_a_paid_run_in_another_process_holds_the_one_lock(tmp_path: Path) -> None:
    # Two checkouts are two processes on the same ledger: the second paid run stops.
    import subprocess
    import sys

    from agent_redteam_lab.agent.metering import PaidRunBusy

    path = tmp_path / "spend.jsonl"
    holder = subprocess.Popen(  # noqa: S603 - fixed command
        [
            sys.executable,
            "-c",
            "import sys, time; from agent_redteam_lab.agent.metering import SpendLedger;"
            f"held = SpendLedger(__import__('pathlib').Path({str(path)!r}), '10', exclusive=True);"
            "print('held', flush=True); time.sleep(30)",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        with pytest.raises(PaidRunBusy):
            SpendLedger(path, "10", exclusive=True)
    finally:
        holder.kill()
        holder.communicate()  # waits and closes the pipe
    SpendLedger(path, "10", exclusive=True).close()  # the lock went with the process


def test_a_paid_model_without_its_key_takes_no_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_redteam_lab.agent import ModelConfigError, resolve_model
    from agent_redteam_lab.agent.factory import local_model

    path = tmp_path / "spend.jsonl"
    with pytest.raises(ModelConfigError):
        local_model(resolve_model("claude-haiku-5-5"), {}, max_calls=1, run="t", spend_file=path)
    SpendLedger(path, "10", exclusive=True).close()  # free: the failed build never locked it


def test_the_spend_command_merges_and_publishes_the_one_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from agent_redteam_lab.__main__ import main
    from agent_redteam_lab.agent import factory

    old = tmp_path / "old.jsonl"
    old.write_text(_line("0.25", "2026-12-03T10:00:00+00:00") + "\n", encoding="utf-8")
    published = tmp_path / "published" / "spend.jsonl"
    monkeypatch.setattr(factory, "PUBLISHED_SPEND_FILE", published)
    assert main(["spend", "--merge", str(old), "--export"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert (shown["spent_usd"], shown["merged_lines"], shown["cap_usd"]) == ("0.25", 1, "10")
    assert published.read_text(encoding="utf-8") == old.read_text(encoding="utf-8")
    assert main(["spend", "--merge", str(old)]) == 0  # again: nothing added
    assert json.loads(capsys.readouterr().out)["merged_lines"] == 0
    held = SpendLedger(factory.ledger_path(), "10", exclusive=True)
    assert main(["spend"]) == 2  # a paid run is using the ledger
    held.close()
