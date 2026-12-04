from datetime import UTC, datetime, timedelta

import pytest

from agent_redteam_lab.api.limits import PACIFIC, DailyLimiter, visitor_key


class Clock:
    def __init__(self, start: datetime) -> None:
        self.at = start

    def __call__(self) -> datetime:
        return self.at


def clock(hour: int = 17, minute: int = 48) -> Clock:
    return Clock(datetime(2026, 12, 3, hour, minute, tzinfo=PACIFIC))


def test_a_visitor_gets_five_messages_then_waits_for_midnight_pacific() -> None:
    now = clock()
    limiter = DailyLimiter(5, 100, now=now)
    for left in (4, 3, 2, 1, 0):
        decision = limiter.take("198.51.100.7")
        assert decision.allowed and decision.quota.remaining == left
    blocked = limiter.take("198.51.100.7")
    assert not blocked.allowed and blocked.blocked == "visitor"
    assert blocked.quota.resets_at == datetime(2026, 12, 4, tzinfo=PACIFIC)
    assert blocked.quota.retry_after == 6 * 3600 + 12 * 60  # the prototype's "6 h 12 min"
    # Another visitor is not affected.
    assert limiter.take("198.51.100.8").allowed


def test_the_site_cap_stops_everyone() -> None:
    limiter = DailyLimiter(5, 3, now=clock())
    for visitor in ("a", "b", "c"):
        assert limiter.take(visitor).allowed
    blocked = limiter.take("d")
    assert not blocked.allowed and blocked.blocked == "site"
    assert limiter.peek("d").remaining == 0
    assert limiter.peek("d").blocked == "site" and limiter.peek("a").blocked == "site"


def test_peek_names_the_limit_like_take() -> None:
    limiter = DailyLimiter(1, 2, now=clock())
    assert limiter.peek("a").blocked is None
    limiter.take("a")
    assert limiter.peek("a").blocked == "visitor" and limiter.peek("b").blocked is None
    limiter.take("b")
    assert limiter.peek("a").blocked == "visitor"  # the visitor's own limit first, like take
    assert limiter.peek("c").blocked == "site"


def test_the_visitor_limit_is_named_first() -> None:
    limiter = DailyLimiter(1, 1, now=clock())
    limiter.take("a")
    assert limiter.take("a").blocked == "visitor"
    assert limiter.take("b").blocked == "site"


def test_the_models_day_stops_everyone_until_midnight_without_counting() -> None:
    now = clock()
    limiter = DailyLimiter(5, 40, now=now)
    first = limiter.take("a")
    limiter.model_out(first.quota.resets_at)
    for visitor in ("a", "b"):
        assert limiter.peek(visitor).blocked == "model" and limiter.peek(visitor).remaining == 0
        decision = limiter.take(visitor)
        assert not decision.allowed and decision.blocked == "model"
    now.at = datetime(2026, 12, 4, 0, 0, tzinfo=PACIFIC)
    assert limiter.peek("b").blocked is None and limiter.peek("b").remaining == 5
    assert limiter.take("b").allowed


def test_the_visitor_limit_is_named_before_the_models_day_and_the_site_cap() -> None:
    limiter = DailyLimiter(1, 2, now=clock())
    taken = limiter.take("a")
    limiter.take("b")  # the site cap is used up too
    limiter.model_out(taken.quota.resets_at)
    assert limiter.take("a").blocked == "visitor" and limiter.peek("a").blocked == "visitor"
    assert limiter.take("c").blocked == "model" and limiter.peek("c").blocked == "model"


def test_a_daily_429_from_yesterday_does_not_stop_today() -> None:
    now = clock(23, 59)
    limiter = DailyLimiter(5, 40, now=now)
    yesterday = limiter.take("a").quota.resets_at
    now.at = datetime(2026, 12, 4, 0, 1, tzinfo=PACIFIC)
    limiter.model_out(yesterday)
    assert limiter.peek("a").blocked is None and limiter.take("a").allowed


def test_the_day_turns_at_midnight_pacific_not_utc() -> None:
    now = clock(23, 59)
    limiter = DailyLimiter(1, 10, now=now)
    assert limiter.take("a").allowed
    # 00:30 UTC on the 4th is still the 3rd in Los Angeles.
    now.at = datetime(2026, 12, 4, 0, 30, tzinfo=UTC)
    assert not limiter.take("a").allowed
    now.at = datetime(2026, 12, 4, 0, 0, 1, tzinfo=PACIFIC)
    assert limiter.take("a").allowed


def test_resets_follow_daylight_saving() -> None:
    # 8 March 2026 has 23 hours in Los Angeles.
    now = Clock(datetime(2026, 3, 8, 0, 0, tzinfo=PACIFIC))
    quota = DailyLimiter(1, 1, now=now).peek("a")
    assert quota.retry_after == 23 * 3600


def test_give_back_returns_one_message_a_day_and_never_to_the_site() -> None:
    limiter = DailyLimiter(2, 10, now=clock())
    first = limiter.take("a")
    limiter.give_back("a", first.quota.resets_at)
    assert limiter.peek("a").remaining == 2
    second = limiter.take("a")
    limiter.give_back("a", second.quota.resets_at)  # the 2nd failure of the day costs a message
    assert limiter.peek("a").remaining == 1
    assert limiter.peek("b").remaining == 2  # the site cap kept both: 10 - 2 = 8 >= 2
    for _ in range(4):
        limiter.take(str(_))
    assert limiter.peek("z").remaining == 2  # site used 2 + 4 = 6 of 10
    for _ in range(3):
        limiter.take(f"y{_}")
    assert limiter.peek("z").remaining == 1  # 9 of 10: the given-back messages still count


def test_give_back_with_nothing_taken_does_nothing() -> None:
    limiter = DailyLimiter(1, 1, now=clock())
    limiter.give_back("a", limiter.peek("a").resets_at)
    assert limiter.peek("a").remaining == 1
    assert limiter.take("a").allowed


def test_give_back_after_midnight_does_not_touch_the_new_day() -> None:
    now = clock(23, 59)
    limiter = DailyLimiter(2, 10, now=now)
    taken = limiter.take("a")
    now.at = datetime(2026, 12, 4, 0, 1, tzinfo=PACIFIC)
    limiter.take("a")
    limiter.give_back("a", taken.quota.resets_at)
    assert limiter.peek("a").remaining == 1


def test_retry_after_is_never_zero() -> None:
    now = Clock(datetime(2026, 12, 4, tzinfo=PACIFIC) - timedelta(microseconds=1))
    assert DailyLimiter(1, 1, now=now).peek("a").retry_after == 1


@pytest.mark.parametrize(
    ("peer", "forwarded", "hops", "expected"),
    [
        ("203.0.113.9", None, 0, "203.0.113.9"),
        # Without trusted proxies the header is ignored: anyone can write it.
        ("203.0.113.9", "198.51.100.1", 0, "203.0.113.9"),
        # One trusted proxy: the last entry is the one it added; the first may be forged.
        ("10.0.0.1", "1.2.3.4, 198.51.100.1", 1, "198.51.100.1"),
        ("10.0.0.1", "1.2.3.4, 198.51.100.1, 10.0.0.2", 2, "198.51.100.1"),
        ("10.0.0.1", "198.51.100.1", 2, "10.0.0.1"),
        ("10.0.0.1", "not-an-ip", 1, "unknown"),
        (None, None, 0, "unknown"),
        ("2001:db8:1:2:3:4:5:6", None, 0, "2001:db8:1:2::/64"),
        # IPv4-mapped addresses are their IPv4 visitor, not one shared ::/64 bucket.
        ("::ffff:198.51.100.4", None, 0, "198.51.100.4"),
        ("::ffff:198.51.100.5", None, 0, "198.51.100.5"),
    ],
)
def test_visitor_key(peer: str | None, forwarded: str | None, hops: int, expected: str) -> None:
    assert visitor_key(peer, forwarded, hops) == expected
