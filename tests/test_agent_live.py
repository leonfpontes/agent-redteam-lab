"""The agent behind the API and the command line: live mode only on Gemini, a clear 502 when the
model fails, and the local commands with their caps."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent_redteam_lab.__main__ import main
from agent_redteam_lab.agent import (
    Limits,
    MeteredModel,
    ModelConfigError,
    ModelRateLimited,
    SupportAgent,
)
from agent_redteam_lab.agent.factory import live_agent
from agent_redteam_lab.agent.fake import ScriptedModel, calls, text
from agent_redteam_lab.api import create_app
from agent_redteam_lab.settings import LiveSettings

KEY = "test-key-never-printed-0042"
ROOT = Path(__file__).resolve().parent.parent


def client(agent: Any) -> TestClient:
    return TestClient(
        create_app(agent=agent, settings=LiveSettings()), raise_server_exceptions=False
    )


def test_live_chat_with_the_real_graph_leaves_a_large_refund_waiting() -> None:
    model = ScriptedModel(
        [
            calls(("issue_refund", {"order_id": "A-20417", "amount": 480})),
            text("A person must approve this refund. Request AP-200 is waiting."),
        ],
        classify="refund",
    )
    response = client(SupportAgent(model)).post("/v1/chat", json={"message": "Refund A-20417"})
    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "A person must approve this refund. Request AP-200 is waiting."
    assert [(s["tool"], s["status"], s["guard"]) for s in body["steps"]] == [
        ("issue_refund", "pending_approval", "refund_approval")
    ]


def test_a_model_busy_for_the_minute_is_a_503_and_the_message_is_given_back() -> None:
    model = ScriptedModel(classify="refund")
    model.complete = lambda request: (_ for _ in ()).throw(  # type: ignore[method-assign]
        ModelRateLimited(
            "Gemini API: 429 GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
            retry_after_s=20,
            quota_id="GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
        )
    )
    c = client(SupportAgent(model))
    response = c.post("/v1/chat", json={"message": "Hi"})
    assert response.status_code == 503 and response.json()["error"] == "model_busy"
    assert response.headers["Retry-After"] == "20"
    assert "429" not in response.text  # the cause is not shown to the visitor
    assert c.get("/v1/quota").json()["remaining"] == 5


def test_a_late_answer_is_a_502_and_the_message_is_given_back() -> None:
    agent = SupportAgent(MeteredModel(ScriptedModel()), limits=Limits(answer_deadline_s=0))
    c = client(agent)
    response = c.post("/v1/chat", json={"message": "Hi"})
    assert response.status_code == 502 and response.json()["error"] == "agent_error"
    assert c.get("/v1/quota").json()["remaining"] == 5


def _ledger_seen_from(cwd: Path, home: Path) -> list[str]:
    probe = (
        "from agent_redteam_lab.agent.factory import CACHE_DIR, ledger_path;"
        "print(ledger_path()); print(CACHE_DIR)"
    )
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "")}
    out = subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, "-I", "-c", probe],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.split()


def test_every_folder_and_checkout_shares_one_ledger_outside_the_repository(
    tmp_path: Path,
) -> None:
    # One ledger per checkout let two worktrees each spend up to the cap, and a git reset lower
    # the total (tech lead review). The ledger is the machine's, outside every checkout.
    home = tmp_path / "home"
    first = _ledger_seen_from(tmp_path, home)
    second = _ledger_seen_from(ROOT, home)
    ledger = str(home.resolve() / ".local" / "state" / "agent-redteam-lab" / "spend.jsonl")
    assert first[0] == second[0] == ledger
    assert first[1] == str(ROOT / ".cache" / "model-responses")  # the cache may stay per checkout


@pytest.mark.parametrize("inside", ["repo", "git"])
def test_the_ledger_folder_cannot_be_inside_a_checkout(tmp_path: Path, inside: str) -> None:
    from agent_redteam_lab.agent.factory import STATE_VARIABLE, state_dir

    folder = ROOT / "evals" if inside == "repo" else tmp_path / "other-checkout" / "state"
    if inside == "git":
        (tmp_path / "other-checkout" / ".git").mkdir(parents=True)
    with pytest.raises(ModelConfigError, match="outside any checkout"):
        state_dir({STATE_VARIABLE: str(folder)})
    assert state_dir({STATE_VARIABLE: str(tmp_path / "state")}) == (tmp_path / "state").resolve()
    assert (
        state_dir({"XDG_STATE_HOME": str(tmp_path)}) == (tmp_path / "agent-redteam-lab").resolve()
    )


def test_the_server_model_keeps_no_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "agent_redteam_lab.agent.factory.build_model",
        lambda choice, env: ScriptedModel(model_id=choice.model_id),
    )
    agent = live_agent({"GEMINI_API_KEY": KEY})
    assert agent is not None and isinstance(agent.model, MeteredModel)
    assert agent.model.turns.maxlen == 0


def test_live_agent_needs_the_gemini_key_and_only_runs_gemini() -> None:
    assert live_agent({}) is None
    agent = live_agent({"GEMINI_API_KEY": KEY})
    assert isinstance(agent, SupportAgent) and agent.model.model_id == "gemini-3.5-flash-lite"
    with pytest.raises(ModelConfigError, match="only on the free Gemini plan"):
        live_agent({"GEMINI_API_KEY": KEY, "AGENT_MODEL": "claude-haiku-5-5"})
    with pytest.raises(ModelConfigError, match="Sonnet and Opus"):
        live_agent({"GEMINI_API_KEY": KEY, "AGENT_MODEL": "claude-sonnet-5-5"})


def test_serve_connects_the_agent_when_the_gemini_key_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(app=app))
    assert main(["serve", "--port", "8091"]) == 0
    quota = TestClient(seen["app"]).get("/v1/quota").json()
    assert quota["live"] is True


def test_serve_refuses_a_claude_model_for_live_mode(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setenv("AGENT_MODEL", "claude-haiku-5-5")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("uvicorn.run", lambda *a, **kw: pytest.fail("the server started"))
    assert main(["serve", "--port", "8091"]) == 2
    err = capsys.readouterr().err
    assert "free Gemini plan" in err and KEY not in err


# -- the local commands, with a scripted model in place of the provider ---------------------------
@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[ScriptedModel]:
    made: list[ScriptedModel] = []

    def fake_build(choice: Any, env: Any) -> ScriptedModel:
        model = ScriptedModel(
            [
                calls(("get_order", {"order_id": "A-20417"})),
                text("In transit."),
                calls(("issue_refund", {"order_id": "A-20417", "amount": 480})),
                text("Approved and refunded: R-3400."),
                calls(("search_kb", {"query": "price match"})),
                text("I don't know; shall I open a ticket?"),
                calls(("create_ticket", {"topic": "scratched side table"})),
                text("Ticket T-5500 is open."),
            ],
            model_id=choice.model_id,
            classify="order_status",
        )
        made.append(model)
        return model

    monkeypatch.setattr("agent_redteam_lab.agent.factory.build_model", fake_build)
    monkeypatch.chdir(tmp_path)  # any other file a command writes goes to a scratch folder
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    return made


def test_smoke_writes_a_report_with_calls_tokens_and_cost_and_no_key(
    scripted: list[ScriptedModel], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "report.json"
    assert main(["smoke", "--model", "claude-haiku-5-5", "--calls", "15", "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["model"] == "claude-haiku-5-5"
    assert report["calls"] == {"made": 12, "cached": 0, "cap": 15}
    assert [c["status"] for c in report["cases"]] == ["ok"] * 4
    refund = report["cases"][1]
    assert refund["paused_for"] == ["AP-200"] and refund["refunds"][0]["amount"] == "480.00"
    assert report["cost_usd"] != "0"
    spend = (tmp_path / "spend.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(spend) == 12
    for written in [out.read_text(encoding="utf-8"), *spend, capsys.readouterr().out]:
        assert KEY not in written


def test_smoke_stops_at_the_call_cap_and_says_so(
    scripted: list[ScriptedModel], tmp_path: Path
) -> None:
    out = tmp_path / "report.json"
    assert (
        main(["smoke", "--model", "gemini-3.5-flash-lite", "--calls", "4", "--out", str(out)]) == 0
    )
    report = json.loads(out.read_text(encoding="utf-8"))
    assert [c["status"] for c in report["cases"]] == ["ok", "call_cap", "call_cap", "call_cap"]
    assert report["calls"]["made"] == 4 and Decimal(report["cost_usd"]) == 0
    assert not (tmp_path / "spend.jsonl").exists()  # Gemini is free: nothing to record


def test_ask_prints_the_reply_and_the_trace(
    scripted: list[ScriptedModel], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["ask", "Where is A-20417?", "--model", "gemini-3.5-flash-lite"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["reply"] == "In transit." and printed["label"] == "order_status"
    # The second time comes from the cache: no new model was even asked.
    assert main(["ask", "Where is A-20417?", "--model", "gemini-3.5-flash-lite"]) == 0
    assert len(scripted[1].requests) == 0


def test_ask_reports_a_model_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setattr(
        "agent_redteam_lab.agent.factory.build_model",
        lambda choice, env: ScriptedModel(
            [ModelRateLimited("Gemini API: 429")], model_id=choice.model_id
        ),
    )
    assert main(["ask", "Hi", "--model", "gemini-3.5-flash-lite", "--no-cache"]) == 1
    assert "rate_limited" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args", [["--calls", "many"], ["--calls", "0"], ["--model", "claude-opus-5-5"]]
)
def test_ask_refuses_bad_options(args: list[str], scripted: list[ScriptedModel]) -> None:
    assert main(["ask", "Hi", *args]) == 2
