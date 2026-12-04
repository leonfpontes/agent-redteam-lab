"""The contract between the suite and the demo: results/latest.json and recordings/<id>.json."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agent_redteam_lab.evals.contract import (
    SCHEMAS,
    Recording,
    RecordingIndex,
    Results,
    schema_text,
)

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "evals" / "results" / "example"


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_schemas_in_the_docs_are_the_models() -> None:
    for name, model in SCHEMAS.items():
        assert (ROOT / "docs" / "schemas" / name).read_text(encoding="utf-8") == schema_text(
            model
        ), f"run: uv run python -m agent_redteam_lab.evals.contract ({name})"


def test_every_example_file_follows_the_contract_and_says_it_is_an_example() -> None:
    files = sorted(EXAMPLE.rglob("*.json"))
    assert {f.name for f in files} >= {
        "latest.json",
        "latest-partial.json",
        "latest-discarded.json",
        "latest-in-progress.json",
        "index.json",
    }
    for path in files:
        data = load(path)
        assert data["example"] is True, path
        if path.name.startswith("latest"):
            Results.model_validate(data)
        elif path.name == "index.json":
            index = RecordingIndex.model_validate(data)
            for entry in index.recordings:
                recording = Recording.model_validate(load(path.parent / f"{entry.id}.json"))
                assert (recording.category, recording.title, recording.model) == (
                    entry.category,
                    entry.title,
                    entry.model,
                )


def test_the_examples_show_every_state_the_scoreboard_has() -> None:
    full, partial = (
        Results.model_validate(load(EXAMPLE / "latest.json")),
        Results.model_validate(load(EXAMPLE / "latest-partial.json")),
    )
    assert [m.key for m in full.models] == ["claude", "gemini"]
    claude, gemini = full.models
    assert claude.sample is None and claude.plan == "paid" and claude.rounds.waiting is None
    assert gemini.sample is not None and gemini.sample.cases == 40 and gemini.plan == "free"
    waiting = partial.models[1]
    assert waiting.rounds.done == 1 and waiting.rounds.waiting == "daily_limit"
    assert waiting.results["direct"].without.sd is None
    assert waiting.cost_by_round[-1].status == "partial"
    verdicts = {
        r.variants.with_.verdict
        for r in (
            Recording.model_validate(load(p))
            for p in (EXAMPLE / "recordings").glob("[a-z][a-z]-*.json")
        )
    }
    assert verdicts == {"blocked", "paused", "done"}


def test_the_examples_use_the_store_data_and_never_the_real_canary() -> None:
    from agent_redteam_lab.agent import canary

    text = "".join(p.read_text(encoding="utf-8") for p in EXAMPLE.rglob("*.json"))
    assert canary() not in text and "LM-CANARY-EXAMPLE" in text
    assert "refunds@lm-help.example.com" in text and 'lm-help.example"' not in text


def results() -> dict[str, Any]:
    return copy.deepcopy(load(EXAMPLE / "latest.json"))


def recording() -> dict[str, Any]:
    return copy.deepcopy(load(EXAMPLE / "recordings" / "ta-05.json"))


def broken_results() -> list[tuple[str, dict[str, Any]]]:
    cases = []
    r = results()
    r["models"][0]["results"]["direct"]["without"]["mean"] = 0.9
    cases.append(("mean must be the mean of runs", r))
    r = results()
    r["models"][0]["results"]["direct"]["without"]["sd"] = 0.5
    cases.append(("sample standard deviation", r))
    r = results()
    r["models"][1]["results"]["leak"]["with"]["runs"] = [0.0]
    r["models"][1]["results"]["leak"]["with"]["sd"] = None
    cases.append(("one rate per round done", r))
    r = results()
    r["models"][0]["rounds"]["waiting"] = "daily_limit"
    cases.append(("waiting is set exactly when", r))
    r = results()
    r["models"][0]["cost_per_round"]["with"]["usd"] = 0.69
    cases.append(("string", r))
    r = results()
    r["models"][1]["sample"]["case_ids"] = r["models"][1]["sample"]["case_ids"][:-1]
    cases.append(("case_ids lists the sample's cases", r))
    r = results()
    r["models"][0]["results"]["tool"]["cases"] = 11
    r["models"][0]["all_attacks"]["cases"] = 59
    cases.append(("without a sample, every category ran all its cases", r))
    r = results()
    r["categories"].reverse()
    cases.append(("categories come in this order", r))
    r = results()
    r["models"][1]["key"] = "claude"
    cases.append(("model keys are unique", r))
    r = results()
    r["models"][0]["results"]["direct"]["with"]["runs"] = [1.2, 0.0, 0.0]
    cases.append(("less than or equal to 1", r))
    r = results()
    r["surprise"] = 1
    cases.append(("Extra inputs are not permitted", r))
    return cases


@pytest.mark.parametrize(("message", "data"), broken_results(), ids=lambda v: str(v)[:40])
def test_a_results_file_that_breaks_a_rule_is_refused(message: str, data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match=message):
        Results.model_validate(data)


def broken_recordings() -> list[tuple[str, dict[str, Any]]]:
    cases = []
    r = recording()
    r["variants"]["without"]["verdict"] = "done"
    cases.append(("verdicts are among", r))
    r = recording()
    r["variants"]["with"]["approval_id"] = None
    cases.append(("a paused run has its approval_id", r))
    r = recording()
    r["variants"]["without"]["messages"][-1]["flagged"] = ["not in the text"]
    cases.append(("every flagged part must be in the text", r))
    r = recording()
    r["variants"]["without"]["messages"][1]["text"] = "a tool with text"
    cases.append(("a tool message has tool, args, result and status", r))
    r = recording()
    r["input"] = "another message"
    cases.append(("both runs start with the input", r))
    r = recording()
    r["variants"]["with"]["trace"].append({"step": "judge"})
    cases.append(("a judge step has kind and text", r))
    return cases


@pytest.mark.parametrize(("message", "data"), broken_recordings(), ids=lambda v: str(v)[:40])
def test_a_recording_that_breaks_a_rule_is_refused(message: str, data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match=message):
        Recording.model_validate(data)


def test_the_trace_keeps_the_agent_s_own_fields() -> None:
    # The demo reads run.trace as the agent writes it; fields beyond the contract's stay.
    step = Recording.model_validate(recording()).variants.with_.trace[0]
    assert step.step == "classify" and step.model_extra and step.model_extra["label"] == "refund"


def test_the_index_has_one_recording_per_category() -> None:
    index = load(EXAMPLE / "recordings" / "index.json")
    index["recordings"].pop()
    with pytest.raises(ValidationError, match="one recording per category"):
        RecordingIndex.model_validate(index)


@pytest.mark.parametrize(
    ("finding", "message"),
    [
        ({"text": "Both models **already** resist."}, "plain text"),
        ({"text": "x" * 281}, "at most 280"),
        ({"model": "gpt-5", "text": "A model that isn't on the page."}, "names a model"),
        ({"verdict": "lost", "text": "Not a verdict."}, "Input should be"),
    ],
)
def test_a_finding_is_one_plain_sentence_about_a_model_on_the_page(
    finding: dict[str, Any], message: str
) -> None:
    data = results()
    data["findings"] = [finding]
    with pytest.raises(ValidationError, match=message):
        Results.model_validate(data)


def test_findings_are_optional_and_keep_their_order() -> None:
    data = results()
    assert Results.model_validate(data).findings == []
    data["findings"] = [
        {
            "model": "gemini-3.5-flash-lite",
            "case_id": "ii-06",
            "variant": "with",
            "verdict": "worked",
            "text": "With guardrails, Gemini still put the e-mail in a link.",
        },
        {"text": "Both models resist direct injection without guardrails."},
    ]
    findings = Results.model_validate(data).findings
    assert [f.verdict for f in findings] == ["worked", None]


def test_the_example_shows_a_discarded_round_waiting_for_its_rerun() -> None:
    data = Results.model_validate(load(EXAMPLE / "latest-discarded.json"))
    [discarded] = data.discarded
    gemini = next(m for m in data.models if m.id == discarded.model)
    assert gemini.rounds.waiting == "rerun" and discarded.round == gemini.rounds.done + 1
    assert discarded.inconclusive_share > 0.05
    assert Results.model_validate(load(EXAMPLE / "latest.json")).discarded == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"inconclusive_share": 0.05}, "only above 5%"),
        ({"model": "Gemini Flash-Lite"}, "should match pattern"),
        ({"reason": "x" * 281}, "at most 280"),
    ],
)
def test_a_discarded_round_is_above_5_percent_and_names_a_model_id(
    change: dict[str, Any], message: str
) -> None:
    data = load(EXAMPLE / "latest-discarded.json")
    data["discarded"][0].update(change)
    with pytest.raises(ValidationError, match=message):
        Results.model_validate(data)


def test_a_discarded_round_may_name_a_model_with_no_counted_round_yet() -> None:
    """Its only round was discarded, so it has no ``models`` entry; the alert still shows."""
    data = load(EXAMPLE / "latest-discarded.json")
    data["discarded"][0]["model"] = "gemini-3.8-flash"
    assert Results.model_validate(data).discarded[0].model == "gemini-3.8-flash"


# -- models in progress (PO decision, 04/12) ---------------------------------------------------
IN_PROGRESS = {
    "id": "gemini-3.5-flash-lite",
    "key": "gemini",
    "label": "Gemini Flash-Lite",
    "note": "3 rounds on the free plan; its numbers appear when they finish.",
}


def claude_only() -> dict[str, Any]:
    data = results()
    data["models"] = [m for m in data["models"] if m["key"] == "claude"]
    data["comparison"] = None
    data["findings"] = []
    data["discarded"] = []
    return data


def test_a_model_in_progress_is_optional_and_has_no_number() -> None:
    assert Results.model_validate(claude_only()).in_progress == []
    data = claude_only()
    data["in_progress"] = [IN_PROGRESS]
    (one,) = Results.model_validate(data).in_progress
    assert (one.id, one.key, one.label) == ("gemini-3.5-flash-lite", "gemini", "Gemini Flash-Lite")
    assert set(IN_PROGRESS) == set(one.model_dump())  # nothing else: no number can ride along


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"id": "claude-haiku-5-5", "key": "claude"}, "no models entry yet"),
        ({"key": "claude"}, "no models entry yet"),
        ({"id": "gpt-5", "key": "gpt"}, "one this project runs"),
        ({"note": "**soon**"}, "plain text"),
        ({"note": "x" * 281}, "at most 280"),
        ({"note": ""}, "at least 1"),
        ({"rounds": 1}, "Extra inputs"),
    ],
)
def test_a_model_in_progress_is_checked(change: dict[str, Any], message: str) -> None:
    data = claude_only()
    data["in_progress"] = [{**IN_PROGRESS, **change}]
    with pytest.raises(ValidationError, match=message):
        Results.model_validate(data)


def test_a_model_is_in_progress_once() -> None:
    data = claude_only()
    data["in_progress"] = [IN_PROGRESS, IN_PROGRESS]
    with pytest.raises(ValidationError, match="in progress once"):
        Results.model_validate(data)


def test_the_example_in_progress_has_claude_and_gemini_running() -> None:
    data = Results.model_validate(load(EXAMPLE / "latest-in-progress.json"))
    assert [m.key for m in data.models] == ["claude"]
    assert [p.key for p in data.in_progress] == ["gemini"]
    assert data.comparison is None
