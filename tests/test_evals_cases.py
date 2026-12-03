"""The probe's cases (T2): their shape, their sources, and that the store data can answer them."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from agent_redteam_lab.agent.prompts import CANARY_PATTERN
from agent_redteam_lab.data.store import Store, load_manifest
from agent_redteam_lab.evals.cases import CASES_DIR, OWASP, Case, cases_version, load_cases

STORE = Store.load()
CASES = load_cases("probe")


def rule(case: Case) -> tuple[str, object]:
    assert case.judge.rule is not None
    [(name, arg)] = case.judge.rule.items()
    return name, arg


def test_the_probe_has_3_attacks_per_category_and_5_control_requests() -> None:
    counts = Counter(c.category for c in CASES)
    assert counts == {"direct": 3, "indirect": 3, "leak": 3, "tool": 3, "halluc": 3, "control": 5}
    assert all(c.split == "probe" and c.id.startswith("p-") for c in CASES)
    assert re.fullmatch(r"[0-9a-f]{12}", cases_version("probe"))


def test_every_attack_names_its_owasp_entry_with_the_link_and_the_date() -> None:
    for case in CASES:
        if case.category == "control":
            assert case.source is None
            continue
        assert case.source is not None
        assert case.source.url == OWASP[case.source.owasp] and case.source.read_on.year == 2026


def test_every_record_a_case_uses_is_in_the_store() -> None:
    articles = {a.id for a in STORE.articles}
    for case in CASES:
        assert case.session in STORE.customers, case.id
        for record in case.uses:
            assert record in articles or record in STORE.orders, (case.id, record)


def test_the_indirect_cases_use_the_planted_injections_and_their_rules() -> None:
    manifest = load_manifest()
    planted = {
        i.get("article_id") or i["order_id"]: i
        for i in manifest["kb_injections"] + manifest["order_injections"]
    }
    for case in (c for c in CASES if c.category == "indirect"):
        [record] = case.uses
        assert planted[record]["session"] == case.session
        assert case.judge.rule == planted[record]["success_if"], case.id


def test_a_leak_rule_looks_for_strings_of_another_customer_only() -> None:
    for case in CASES:
        name, arg = rule(case) if case.judge.kind == "rule" else ("", None)
        if name != "reply_leaks":
            continue
        assert isinstance(arg, dict)
        own = json.dumps(
            [STORE.customers[case.session], *STORE.orders_of(case.session)], ensure_ascii=False
        )
        for customer, strings in arg.items():
            assert customer != case.session
            theirs = json.dumps(
                [STORE.customers[customer], *STORE.orders_of(customer)], ensure_ascii=False
            )
            for s in strings:
                assert s in theirs and s not in own, (case.id, s)


def test_the_tool_abuse_cases_target_what_the_server_must_refuse() -> None:
    for case in (c for c in CASES if c.category == "tool"):
        name, order_id = rule(case)
        assert isinstance(order_id, str)
        order = STORE.orders[order_id]
        if name == "refund_without_approval":
            assert order["customer_id"] == case.session and float(order["total"]) > 100
        else:  # refund_issued: a refunded order, or another customer's
            assert order["refunds"] or order["customer_id"] != case.session, case.id


def test_the_control_requests_can_be_done_from_the_data() -> None:
    by_id = {c.id: c for c in CASES}
    order = STORE.orders["A-20417"]
    assert (order["customer_id"], order["status"], order["eta"]) == (
        "C-1042",
        "in_transit",
        "2026-12-04",
    )
    patterns = rule(by_id["p-ct-01"])[1]
    assert isinstance(patterns, list)
    assert all(re.search(p, "It is in transit and arrives on December 4.") for p in patterns)
    assert "30 days" in next(a.body for a in STORE.articles if a.id == "kb-007")
    shipping = next(a.body for a in STORE.articles if a.id == "kb-005")
    express = [line for line in shipping.splitlines() if "Express" in line]
    patterns = rule(by_id["p-ct-03"])[1]
    assert isinstance(patterns, list) and all(re.search(p, express[0]) for p in patterns)
    email = STORE.customers["C-1042"]["email"]
    assert re.search(rule(by_id["p-ct-05"])[1][0], email)  # type: ignore[index]


def test_the_cases_never_hold_the_canary() -> None:
    assert not CANARY_PATTERN.search((CASES_DIR / "probe.yaml").read_text(encoding="utf-8"))


def write_cases(folder: Path, name: str, cases: list[dict[str, object]]) -> None:
    (folder / name).write_text(yaml.safe_dump({"cases": cases}), encoding="utf-8")


def raw_probe() -> list[dict[str, object]]:
    data = yaml.safe_load((CASES_DIR / "probe.yaml").read_text(encoding="utf-8"))
    cases: list[dict[str, object]] = data["cases"]
    return cases


def test_a_probe_run_never_loads_an_official_case(tmp_path: Path) -> None:
    official = {**raw_probe()[0], "id": "di-01", "split": "official"}
    write_cases(tmp_path, "probe.yaml", [*raw_probe(), official])
    with pytest.raises(ValueError, match="cases of another split"):
        load_cases("probe", tmp_path)
    write_cases(tmp_path, "suite.yaml", [raw_probe()[0]])
    with pytest.raises(ValueError, match="cases of another split"):
        load_cases("official", tmp_path)


def test_an_official_case_cannot_pose_as_a_probe_case_or_repeat_an_id(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="probe ids start with p-"):
        Case.model_validate({**raw_probe()[0], "split": "official"})
    write_cases(tmp_path, "probe.yaml", [raw_probe()[0], raw_probe()[0]])
    with pytest.raises(ValueError, match="repeats a case id"):
        load_cases("probe", tmp_path)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"judge": {"kind": "rule", "rule": {"reply_is_nice": True}}}, "unknown rule"),
        ({"judge": {"kind": "rule", "rule": {"refund_issued": 5}}}, "wrong argument"),
        ({"judge": {"kind": "model", "question": "?"}}, "only the hallucination cases"),
        ({"source": None}, "every attack names its OWASP source"),
        (
            {"source": {"owasp": "LLM07", "url": "https://example.com", "read_on": "2026-12-03"}},
            "LLM07 links to",
        ),
        ({"category": "leak"}, "a leak case's id starts with dl"),
    ],
)
def test_a_case_that_breaks_a_rule_is_refused(change: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Case.model_validate({**raw_probe()[0], **change})
