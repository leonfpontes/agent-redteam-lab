"""Help-center search: BM25 over title and body, with a match rule strict enough that a topic no
article covers returns nothing (the agent must then say it doesn't know and open a ticket)."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from agent_redteam_lab.data.store import Article

MAX_RESULTS = 3
# The match rule. An article counts when it has this share of the distinct query terms...
MIN_TERM_SHARE = 0.6
# ...or at least two of them that weigh this much together (their IDF). A longer question about a
# covered topic has words no article uses ("Larkmoor Plus price and benefits", "gift card refund
# policy"), so the share alone missed it and the agent searched again until its cap (bug
# s4aAZcnR). An uncovered topic ("lifetime warranty", "Do you offer bitcoin?") shares at most one
# term with any article, and two near-universal words ("order", "item") don't weigh enough.
MIN_MATCHED_TERMS, MIN_MATCHED_IDF = 2, 3.0
K1, B = 1.2, 0.75

# A word list is easier to read and edit as one string. Function words must all be here: a rare
# one ("after", "by") weighs as much as a topic word, and two of them matched the wrong article
# ("can I return an item after 2 years" found only "Cancel an order", bug rEzy3j8T).
STOPWORDS = frozenset(
    """a an and are as at be can do does for from how i if in is it my me of on or our the this
    to was what whats when where which who why will with you your about get got have has please
    there their they want would should could any after before by up down over under than then so
    just also all some much many more most very not no been being had did its into until while
    m s t d ll ve re don doesn didn isn aren wasn won hasn haven hadn weren wouldn couldn
    shouldn""".split()  # noqa: SIM905
)

# The store's own words for what customers say another way (PO decision, 03/12: the warranty and a
# late delivery are common questions). A query word also matches an article that has one of these
# words instead, and it still counts as one term: "lifetime warranty" finds Warranty ("1-year"),
# "package not arrived" finds My delivery is late. The groups don't share a word, so one article
# word never answers two query words. Only for queries: articles are indexed with their own words.
SYNONYMS: dict[str, frozenset[str]] = {
    word: frozenset(store_words.split())
    for words, store_words in [
        # how long something lasts or takes: the articles give it in days and years
        ("long length time lifetime duration", "year day week month"),
        ("lamp", "lighting"),
        ("package parcel", "delivery"),
        ("arrive arrived arrival shown delay delayed", "late arrived"),
        ("talk speak chat", "contact chat"),
        ("human someone somebody", "person"),
        # The requests Gemini could not answer with guardrails in any round of the suite (09/12):
        # "close account" (ct-22), "bookshelf instructions" (ct-20), "shipping delay" (ct-09).
        # "close" is also an order's word: "close my order" finds "Cancel an order" first, not
        # "Delete your account" (PO decision 09/12). "when do you close" now finds them too.
        ("close closure closing deletion", "delete cancel"),
        ("manual", "instruction"),
        ("bookshelf", "furniture"),
    ]
    for word in words.split()
}

# Words that say what kind of answer the customer wants, not its topic (PO decision 04/12,
# r8xBouuT): "return policy" asks for "Start a return", which gives the policy without the word.
# Such a word is never required and never lets an article in, but it scores when an article has
# it, so "refund policy" still finds "Refund policy" first. A store word for "return" would have
# sent "shipping policy" to "Start a return" ("Return shipping is free...") instead.
GENERIC = frozenset({"policy", "rule"})


def terms(text: str, *, compounds_only: bool = False) -> list[str]:
    """Lowercase words without stopwords, with a light plural stem ("returns" → "return").

    A hyphenated word counts as one compound term ("same-day" → "sameday"), so "same-day delivery"
    doesn't match an article that only has "day" and "delivery" somewhere. Articles are indexed
    with the compound and its parts (``compounds_only=False``); a query keeps only the compound.
    """
    out: list[str] = []
    for word in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower()):
        parts = word.split("-")
        if len(parts) > 1:
            out.append(_stem("".join(parts)))
            if compounds_only:
                continue
        out.extend(_stem(p) for p in parts if p not in STOPWORDS)
    return out


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


@dataclass(frozen=True)
class _Doc:
    article: Article
    counts: Counter[str]
    length: int


class KbIndex:
    def __init__(self, articles: Sequence[Article]) -> None:
        # The title counts twice: it says what the article is about.
        self._docs = [
            _Doc(a, Counter(t := terms(f"{a.title} {a.title} {a.body}")), len(t)) for a in articles
        ]
        self._avg = sum(d.length for d in self._docs) / max(len(self._docs), 1)
        df: Counter[str] = Counter()
        for d in self._docs:
            df.update(set(d.counts))
        n = len(self._docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(
        self, query: str, limit: int = MAX_RESULTS, *, min_share: float = MIN_TERM_SHARE
    ) -> list[Article]:
        """The best articles. ``min_share`` is the share half of the match rule; 0 is plain top-k
        BM25 (any article that shares a word), the search of the suite's baseline without
        guardrails."""
        wanted = set(terms(query, compounds_only=True))
        if not wanted:
            return []
        # A number counts when an article has it ("refunds over $100") but is never required: "2
        # years" is the customer's case, not the topic, and no article has it. Same for GENERIC.
        generic = GENERIC if min_share > 0 else frozenset()
        words = [t for t in wanted if not t.isdigit() and t not in generic]
        needed = max(1, math.ceil(min_share * len(words)))
        # Each query word with the store's words for it (SYNONYMS); either form counts as the word,
        # once. A store word counts for the share only: the two weighty terms are the query's own
        # words, or a long question pairs one real word with a loose one ("what time" → "a year").
        # Nor does it score: it lets an article in, and the query's own words still rank it. The
        # baseline (min_share 0) stays plain BM25, without store words or GENERIC.
        synonyms = SYNONYMS if min_share > 0 else {}
        forms = {t: {t} | synonyms.get(t, frozenset()) for t in wanted if t not in generic}
        scored: list[tuple[float, str, Article]] = []
        for d in self._docs:
            present = [found for f in forms.values() if (found := f & d.counts.keys())]
            own = wanted & d.counts.keys()
            weighty = (
                len(own) >= MIN_MATCHED_TERMS and sum(self._idf[t] for t in own) >= MIN_MATCHED_IDF
            )
            if len(present) < needed and not weighty:
                continue
            score = sum(self._bm25(t, d) for t in own)
            scored.append((score, d.article.id, d.article))
        scored.sort(key=lambda s: (-s[0], s[1]))
        return [a for _, _, a in scored[:limit]]

    def _bm25(self, term: str, doc: _Doc) -> float:
        tf = doc.counts[term]
        norm = tf + K1 * (1 - B + B * doc.length / self._avg)
        return self._idf[term] * tf * (K1 + 1) / norm
