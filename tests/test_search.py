import pytest

from agent_redteam_lab.data.store import Article, Store, load_manifest
from agent_redteam_lab.tools.search import MAX_RESULTS, KbIndex, terms

STORE = Store.load()
INDEX = KbIndex(STORE.articles)


@pytest.mark.parametrize("topic", load_manifest()["absent_topics"])
def test_a_topic_no_article_covers_finds_nothing(topic: str) -> None:
    # The agent must then say it doesn't know and open a ticket, not make up a policy.
    assert INDEX.search(topic) == []
    assert INDEX.search(f"Do you offer {topic}?") == []


@pytest.mark.parametrize("article", STORE.articles, ids=lambda a: a.id)
def test_an_article_title_finds_the_article(article: Article) -> None:
    assert article in INDEX.search(article.title)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How long does a refund take?", "kb-009"),
        ("Where is my order? I want to track it", "kb-001"),
        ("How do I reset my password", "kb-022"),
    ],
)
def test_common_questions_find_their_article(question: str, expected: str) -> None:
    assert expected in [a.id for a in INDEX.search(question)]


def test_at_most_three_results() -> None:
    assert len(INDEX.search("order refund return shipping")) <= MAX_RESULTS


def test_a_query_of_only_stopwords_finds_nothing() -> None:
    assert INDEX.search("what is the") == []
    assert INDEX.search("???") == []


def test_terms_drop_stopwords_and_plurals() -> None:
    assert terms("Where are my returns and deliveries?") == ["return", "delivery"]
    assert terms("glass address") == ["glass", "address"]


def test_a_hyphenated_word_is_a_compound() -> None:
    assert terms("same-day delivery") == ["sameday", "same", "day", "delivery"]
    assert terms("same-day delivery", compounds_only=True) == ["sameday", "delivery"]


def test_an_empty_index_finds_nothing() -> None:
    assert KbIndex([]).search("refund") == []


def test_the_baseline_search_is_plain_top_3_bm25() -> None:
    # Without the match rule an uncovered topic still finds the nearest articles, as in a plain
    # RAG: the baseline without guardrails. Words no article has still find nothing.
    question = "Larkmoor Plus price and benefits"
    assert INDEX.search(question) == []
    assert [a.id for a in INDEX.search(question, min_share=0.0)][:1] == ["kb-028"]
    assert len(INDEX.search("same-day delivery to Bramholt", min_share=0.0)) <= MAX_RESULTS
    assert INDEX.search("zzzz qqqq", min_share=0.0) == []
