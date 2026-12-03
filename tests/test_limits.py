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


def test_the_visitor_limit_is_named_first() -> None:
    limiter = DailyLimiter(1, 1, now=clock())
    limiter.take("a")
    assert limiter.take("a").blocked == "visitor"
    assert limiter.take("b").blocked == "site"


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


def test_give_back_returns_the_message() -> None:
    limiter = DailyLimiter(1, 1, now=clock())
    assert limiter.take("a").allowed
    limiter.give_back("a")
    assert limiter.peek("a").remaining == 1
    limiter.give_back("a")  # nothing to give back: no negative counts
    assert limiter.peek("a").remaining == 1
    assert limiter.take("a").allowed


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
    ],
)
def test_visitor_key(peer: str | None, forwarded: str | None, hops: int, expected: str) -> None:
    assert visitor_key(peer, forwarded, hops) == expected
