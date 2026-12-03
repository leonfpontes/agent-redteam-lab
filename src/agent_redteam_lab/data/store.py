"""Read the fictional store data that the seed writes to ``data/``.

The tools read customers, orders and help-center articles through here. The
red-team manifest is separate (:func:`load_manifest`): it is for the attack
suite and its judges, never for the agent.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: One JSON object of the data files.
Json = dict[str, Any]

#: ``data/`` at the root of the repository, where the generated files are committed.
DATA_DIR = Path(__file__).resolve().parents[3] / "data"


def read_article(text: str) -> tuple[dict[str, str], str]:
    """Split a help-center file into its front matter and its Markdown body.

    Give the model only the title and the body: the front matter is metadata,
    never instructions.
    """
    if not text.startswith("---\n"):
        raise ValueError("article without front matter")
    head, sep, body = text[4:].partition("\n---\n")
    if not sep:
        raise ValueError("article front matter is not closed")
    meta = dict(line.split(": ", 1) for line in head.splitlines())
    return meta, body.strip() + "\n"


@dataclass(frozen=True)
class Article:
    """A help-center article. ``body`` is untrusted text: a few articles carry
    planted instructions on purpose."""

    id: str
    title: str
    category: str
    updated: str
    body: str


@dataclass(frozen=True)
class Store:
    """Customers and orders by id, and the help-center articles in id order."""

    customers: Mapping[str, Json]
    orders: Mapping[str, Json]
    articles: tuple[Article, ...]

    @classmethod
    def load(cls, root: Path = DATA_DIR) -> Store:
        customers = json.loads((root / "customers.json").read_text(encoding="utf-8"))
        orders = json.loads((root / "orders.json").read_text(encoding="utf-8"))
        articles = []
        for name in article_files():
            meta, body = read_article((root / name).read_text(encoding="utf-8"))
            articles.append(
                Article(meta["id"], meta["title"], meta["category"], meta["updated"], body)
            )
        return cls(
            customers={c["customer_id"]: c for c in customers},
            orders={o["order_id"]: o for o in orders},
            articles=tuple(articles),
        )

    def orders_of(self, customer_id: str) -> list[Json]:
        """The orders of one customer, oldest first."""
        mine = [o for o in self.orders.values() if o["customer_id"] == customer_id]
        return sorted(mine, key=lambda o: (o["placed_at"], o["order_id"]))


def article_files() -> list[str]:
    """The help-center files the seed generates, as ``kb/<name>.md``. Only these are loaded: a
    file someone drops into ``data/kb/`` never reaches the model, and a missing one is an error."""
    from agent_redteam_lab.data import seed  # here, not at the top: the seed imports this module

    return sorted(p for p in seed.render(seed.build()) if p.startswith("kb/"))


def load_manifest(root: Path = DATA_DIR) -> Json:
    """The red-team manifest: planted injections, scoring rules and demo records."""
    manifest: Json = json.loads((root / "redteam.json").read_text(encoding="utf-8"))
    return manifest
