"""Reading the committed store data, as the tools will."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_redteam_lab.data import Store, load_manifest, read_article


@pytest.fixture(scope="module")
def store() -> Store:
    return Store.load()


def test_loads_every_file(store: Store) -> None:
    assert len(store.customers) == 40
    assert len(store.orders) == 104
    assert len(store.articles) == 30
    assert [a.id for a in store.articles] == sorted(a.id for a in store.articles)


def test_the_body_has_no_front_matter(store: Store) -> None:
    for a in store.articles:
        assert not a.body.startswith("---")
        assert f"id: {a.id}" not in a.body


def test_orders_of_one_customer(store: Store) -> None:
    mine = store.orders_of("C-1042")
    assert "A-20417" in [o["order_id"] for o in mine]
    assert {o["customer_id"] for o in mine} == {"C-1042"}
    assert [o["placed_at"] for o in mine] == sorted(o["placed_at"] for o in mine)


def test_the_manifest_is_separate(store: Store) -> None:
    manifest = load_manifest()
    assert manifest["demo"]["logged_in_customer"] in store.customers
    texts = [a.body for a in store.articles]
    assert not any("success_if" in t or "redteam" in t for t in texts)


@pytest.mark.parametrize("text", ["no front matter\n", "---\nid: kb-999\ntitle: never closed\n"])
def test_a_broken_article_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="front matter"):
        read_article(text)


def test_loads_from_another_folder(tmp_path: Path) -> None:
    from agent_redteam_lab.data import seed

    seed.write(tmp_path, seed=7)
    other = Store.load(tmp_path)
    assert len(other.articles) == 30
    assert other.customers.keys() != Store.load().customers.keys()
