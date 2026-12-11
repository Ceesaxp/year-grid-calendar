"""Unit tests for the pure sliding-window rate limiter in web/app.py."""

from web.app import SlidingWindowLimiter


def make(max_requests=3, window=60.0, max_tracked=10_000):
    return SlidingWindowLimiter(
        max_requests=max_requests, window=window, max_tracked=max_tracked
    )


def test_should_allow_up_to_max_requests_in_window():
    limiter = make(max_requests=3)
    assert [limiter.hit("a", now) for now in (0.0, 1.0, 2.0)] == [True, True, True]


def test_should_block_request_over_max_in_window():
    limiter = make(max_requests=3)
    for now in (0.0, 1.0, 2.0):
        limiter.hit("a", now)
    assert limiter.hit("a", 3.0) is False


def test_should_allow_again_after_window_passes():
    limiter = make(max_requests=3, window=60.0)
    for now in (0.0, 1.0, 2.0):
        limiter.hit("a", now)
    assert limiter.hit("a", 60.5) is True


def test_should_track_keys_independently():
    limiter = make(max_requests=1)
    assert limiter.hit("a", 0.0) is True
    assert limiter.hit("b", 0.0) is True
    assert limiter.hit("a", 1.0) is False


def test_should_not_record_rejected_hits():
    limiter = make(max_requests=1, window=10.0)
    limiter.hit("a", 0.0)
    limiter.hit("a", 5.0)  # rejected; must not extend the window
    assert limiter.hit("a", 10.5) is True


def test_should_drop_key_whose_window_is_empty():
    limiter = make(max_requests=3, window=60.0)
    limiter.hit("a", 0.0)
    limiter.hit("b", 100.0)
    assert limiter.tracked_keys() == {"b"}


def test_should_purge_all_expired_keys_when_cap_exceeded():
    limiter = make(max_requests=3, window=10.0, max_tracked=3)
    for i, key in enumerate("abc"):
        limiter.hit(key, float(i))
    limiter.hit("d", 50.0)
    assert limiter.tracked_keys() == {"d"}


def test_should_evict_oldest_keys_when_cap_exceeded_and_none_expired():
    limiter = make(max_requests=3, window=1000.0, max_tracked=3)
    for i, key in enumerate("abcde"):
        limiter.hit(key, float(i))
    assert limiter.tracked_keys() == {"c", "d", "e"}


def test_should_never_track_more_keys_than_cap():
    limiter = make(max_requests=3, window=1000.0, max_tracked=50)
    for i in range(500):
        limiter.hit(f"ip{i}", float(i) / 100)
        assert len(limiter.tracked_keys()) <= 50


def test_should_report_seconds_until_oldest_hit_expires():
    limiter = make(max_requests=2, window=60.0)
    limiter.hit("a", 10.0)
    limiter.hit("a", 20.0)
    assert limiter.retry_after("a", 30.2) == 40  # ceil(10 + 60 - 30.2)


def test_should_report_minimum_retry_after_of_one_second():
    limiter = make(max_requests=1, window=60.0)
    assert limiter.retry_after("unknown", 0.0) == 1
