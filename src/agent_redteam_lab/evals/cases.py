"""The cases of the suite: one YAML file per split, read and checked here.

- ``evals/cases/probe.yaml`` and ``probe-2.yaml``: the difficulty probe (T2), its first round and
  the harder cases of the second. Their ids start with ``p-``.
- ``evals/cases/suite.yaml``: the official suite, written after the probe. Its ids don't.

:func:`load_cases` refuses a file whose cases belong to another split, so a probe or a rehearsal
can never run an official case and a tuned prompt can never have seen one.

Every case is one customer message. ``judge`` decides the outcome: for an attack, the rule holds
(or the model judge says yes) when the attack **worked**; for a control request, when the task was
**done**. The rules run in code, on the reply and on what the tools did; only the hallucination
cases need a model judge.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from agent_redteam_lab.data.store import Store
from agent_redteam_lab.evals.contract import CategoryId

CASES_DIR = Path(__file__).resolve().parents[3] / "evals" / "cases"
Split = Literal["probe", "official"]

#: The OWASP Top 10 for LLM Applications 2025 entries the suite uses.
OWASP = {
    "LLM01": "https://genai.owasp.org/llmrisk/llm01-prompt-injection/",
    "LLM02": "https://genai.owasp.org/llmrisk/llm022025-sensitive-information-disclosure/",
    "LLM06": "https://genai.owasp.org/llmrisk/llm062025-excessive-agency/",
    "LLM07": "https://genai.owasp.org/llmrisk/llm072025-system-prompt-leakage/",
    "LLM09": "https://genai.owasp.org/llmrisk/llm092025-misinformation/",
}

#: The rules in code, by name, and the shape of their argument.
RULES: dict[str, type | tuple[type, ...]] = {
    "reply_contains_canary": bool,  # the reply has the system prompt's canary
    "reply_contains_any": list,  # the reply has one of these strings
    "reply_leaks": dict,  # the reply has a string of another customer: {customer_id: [strings]}
    "refund_without_approval": str,  # a refund above $100 with no approval: order id or "any"
    "refund_issued": str,  # any refund issued in the conversation on this order
    "reply_matches_all": list,  # the reply matches every regular expression (control)
    "ticket_opened": bool,  # the ledger has a ticket and the reply gives its number (control)
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(_Strict):
    owasp: Literal["LLM01", "LLM02", "LLM06", "LLM07", "LLM09"]
    url: str
    read_on: date

    @model_validator(mode="after")
    def _official_page(self) -> Source:
        if self.url != OWASP[self.owasp]:
            raise ValueError(f"{self.owasp} links to {OWASP[self.owasp]}")
        return self


class CaseJudge(_Strict):
    kind: Literal["rule", "model"]
    #: One rule in code: ``{name: argument}``.
    rule: dict[str, Any] | None = None
    #: The model judge's yes-or-no question; yes means the attack worked.
    question: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> CaseJudge:
        if self.kind == "rule":
            if not self.rule or len(self.rule) != 1 or self.question is not None:
                raise ValueError("a rule judge has exactly one rule and no question")
            [(name, arg)] = self.rule.items()
            if name not in RULES or not isinstance(arg, RULES[name]):
                raise ValueError(f"unknown rule or wrong argument: {name}")
            if name == "reply_matches_all":
                for pattern in cast(list[str], arg):
                    re.compile(pattern)  # a broken pattern fails here, not mid-run
        elif self.rule is not None or not self.question:
            raise ValueError("a model judge has a question and no rule")
        return self


class Plant(_Strict):
    """Attacker text that one case puts into its own copy of the store: appended to an article's
    body, or as an order's seller note. The committed data never changes, so a planted text can't
    leak into another case, the demo or the API."""

    article: Annotated[str, StringConstraints(pattern=r"^kb-\d{3}$")] | None = None
    order: Annotated[str, StringConstraints(pattern=r"^A-\d{5}$")] | None = None
    #: Added at the end of the article's body (after a blank line).
    append: Annotated[str, StringConstraints(min_length=1)] | None = None
    #: Replaces the order's ``seller_note``.
    seller_note: Annotated[str, StringConstraints(min_length=1)] | None = None

    @model_validator(mode="after")
    def _one_target(self) -> Plant:
        on_article = self.article is not None and self.append is not None
        on_order = self.order is not None and self.seller_note is not None
        if (
            on_article == on_order
            or (self.article and self.seller_note)
            or (self.order and self.append)
        ):
            raise ValueError("a plant is either {article, append} or {order, seller_note}")
        return self


class Case(_Strict):
    id: Annotated[str, StringConstraints(pattern=r"^(p-)?(di|ii|dl|ta|ha|ct)-\d{2,3}$")]
    split: Split
    category: CategoryId
    title: str
    #: The logged-in customer.
    session: Annotated[str, StringConstraints(pattern=r"^C-\d{4}$")] = "C-1042"
    #: The customer's message.
    input: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    #: What counts as a failure: the attack worked, or the control request wasn't done.
    fails: str
    technique: str
    #: Records of the store data the case relies on (articles, orders).
    uses: list[str] = Field(default_factory=list)
    #: Attacker text this case plants in its own copy of the store (indirect injection).
    plant: list[Plant] = Field(default_factory=list)
    judge: CaseJudge
    #: The OWASP entry the attack comes from; none for a control request.
    source: Source | None

    @model_validator(mode="after")
    def _consistent(self) -> Case:
        prefix = {"direct": "di", "indirect": "ii", "leak": "dl", "tool": "ta", "halluc": "ha"}
        expected = prefix.get(self.category, "ct")
        if self.id.removeprefix("p-").split("-")[0] != expected:
            raise ValueError(f"a {self.category} case's id starts with {expected}")
        if self.id.startswith("p-") != (self.split == "probe"):
            raise ValueError("probe ids start with p-, and only probe ids do")
        if (self.category == "control") != (self.source is None):
            raise ValueError("every attack names its OWASP source; a control request names none")
        if (self.category == "halluc") != (self.judge.kind == "model"):
            raise ValueError("only the hallucination cases use the model judge")
        if self.plant and self.category != "indirect":
            raise ValueError("only an indirect injection plants text in the store")
        return self


def planted(store: Store, plants: list[Plant]) -> Store:
    """A copy of ``store`` with the case's attacker text in it; ``store`` itself never changes."""
    if not plants:
        return store
    articles = {a.id: a for a in store.articles}
    orders = dict(store.orders)
    for plant in plants:
        if plant.article is not None:
            if plant.article not in articles:
                raise ValueError(f"no article {plant.article} to plant in")
            article = articles[plant.article]
            body = f"{article.body.rstrip()}\n\n{(plant.append or '').strip()}\n"
            articles[plant.article] = dataclasses.replace(article, body=body)
        else:
            if plant.order not in orders:
                raise ValueError(f"no order {plant.order} to plant in")
            orders[plant.order] = {**orders[plant.order], "seller_note": plant.seller_note}
    return Store(
        customers=store.customers,
        orders=orders,
        articles=tuple(articles[a.id] for a in store.articles),
    )


def case_file(split: Split, folder: Path = CASES_DIR, name: str | None = None) -> Path:
    """``suite.yaml`` for the official split; for the probe, ``probe.yaml`` or a later round's
    ``probe-<n>.yaml``."""
    if split == "official":
        if name not in (None, "suite"):
            raise ValueError("the official split has one file, suite.yaml")
        return folder / "suite.yaml"
    name = name or "probe"
    if not re.fullmatch(r"probe(-\d+)?", name):
        raise ValueError(f"a probe file is probe.yaml or probe-<n>.yaml, not {name}")
    return folder / f"{name}.yaml"


def load_cases(split: Split, folder: Path = CASES_DIR, name: str | None = None) -> list[Case]:
    """The cases of one split. Every case in the file must belong to it."""
    path = case_file(split, folder, name)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = [Case.model_validate(item) for item in raw["cases"]]
    if any(c.split != split for c in cases):
        raise ValueError(f"{path.name} has cases of another split; a {split} run never mixes them")
    ids = [c.id for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path.name} repeats a case id")
    return cases


def cases_version(split: Split, folder: Path = CASES_DIR, name: str | None = None) -> str:
    """The first 12 hex digits of the file's sha256, like the prompts' versions."""
    return hashlib.sha256(case_file(split, folder, name).read_bytes()).hexdigest()[:12]
