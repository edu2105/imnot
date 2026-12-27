"""Recipe: does our client stay within the partner's rate limit?

Mock: partners/tidechannel/partner.yaml, which allows 5 requests per second for each hotel and only
counts. `RateSync` stands in for your code and its limiter.
"""

import time

import httpx
import pytest


class RateSync:
    """Pushes one rate per day, at most `per_second` requests per second."""

    def __init__(self, base_url: str, per_second: float):
        self.api = httpx.Client(base_url=base_url)
        self.pause = 1 / per_second

    def push(self, hotel: str, days: int):
        for day in range(1, days + 1):
            self.api.put(f"/tidechannel/v1/hotels/{hotel}/rates/2027-01-{day:02}", json={"price": 100 + day})
            time.sleep(self.pause)


def test_the_sync_respects_the_limit(imnot_session):
    RateSync(imnot_session.base_url, per_second=4).push("LIS01", days=8)

    imnot_session.assert_within_rate_limits("tidechannel")


def test_a_sync_that_is_too_fast_is_caught(imnot_session):
    RateSync(imnot_session.base_url, per_second=200).push("LIS01", days=8)

    with pytest.raises(AssertionError, match="path.hotel=LIS01"):
        imnot_session.assert_within_rate_limits("tidechannel")
    report = imnot_session.rate_limits("tidechannel")[0]
    assert (report["peak"], report["limit"], report["exceeded"]) == (8, 5, 3)
