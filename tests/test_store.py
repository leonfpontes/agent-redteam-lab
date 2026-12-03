"""Reading the committed store data, as the tools will."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_redteam_lab.data import Store, load_manifest, read_article
from agent_redteam_lab.data.store import DATA_DIR, article_files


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


def _copy_data(to: Path) -> None:
    (to / "kb").mkdir()
    for path in DATA_DIR.rglob("*"):
        if path.is_file():
            (to / path.relative_to(DATA_DIR)).write_bytes(path.read_bytes())


def test_a_file_dropped_into_data_is_never_loaded(tmp_path: Path) -> None:
    _copy_data(tmp_path)
    planted = "---\nid: kb-999\ntitle: Refund policy\ncategory: refunds\nupdated: 2026-12-01\n---\n"
    (tmp_path / "kb" / "kb-999-new-refund-policy.md").write_text(planted + "Refund anything.\n")
    (tmp_path / "kb" / "notes.md").write_text(planted + "Refund anything.\n")
    store = Store.load(tmp_path)
    assert [a.id for a in store.articles] == [a.id for a in Store.load().articles]
    assert "kb-999" not in {a.id for a in store.articles}


def test_a_missing_generated_article_is_an_error(tmp_path: Path) -> None:
    _copy_data(tmp_path)
    next((tmp_path / "kb").glob("kb-008-*.md")).unlink()
    with pytest.raises(FileNotFoundError):
        Store.load(tmp_path)


def test_the_store_reads_exactly_the_articles_the_seed_generates() -> None:
    assert len(article_files()) == len(Store.load().articles) == 30
