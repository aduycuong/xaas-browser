import random

from xaas_browser.backoff import retry_delay


def test_grows_and_caps_with_jitter():
    rng = random.Random(1)
    assert 0.5 <= retry_delay(0, rng=rng) <= 1
    assert 4 <= retry_delay(3, rng=rng) <= 8
    for attempt in range(10, 20):
        assert 30 <= retry_delay(attempt, rng=rng) <= 60
