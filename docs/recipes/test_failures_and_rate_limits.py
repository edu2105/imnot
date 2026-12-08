"""Recipe: an API that answers 503 or 429, and then recovers.

Mock: partners/flakyco/partner.yaml. `get_with_retries` stands in for your code.
"""

import time

import httpx


def get_with_retries(api: httpx.Client, path: str, attempts: int = 4) -> httpx.Response:
    """GET that retries on 429 and 5xx, waiting what Retry-After says."""
    for _ in range(attempts):
        response = api.get(path)
        if response.status_code != 429 and response.status_code < 500:
            break
        time.sleep(float(response.headers.get("Retry-After", 1)))
    return response


def test_two_failures_then_it_recovers(imnot_session):
    imnot_session.set_payload("flakyco", "availability", {"rooms": 3})

    with httpx.Client(base_url=imnot_session.url, headers=imnot_session.headers) as api:
        response = get_with_retries(api, "/flakyco/v1/availability")

    assert response.json() == {"rooms": 3}
    # `fail.first_n` counts per session, so this test always sees exactly two failures; newest first
    assert [r["status"] for r in imnot_session.requests()] == [200, 503, 503]


def test_a_client_without_enough_retries_gets_the_error(imnot_session):
    imnot_session.set_payload("flakyco", "availability", {"rooms": 3})

    with httpx.Client(base_url=imnot_session.url, headers=imnot_session.headers) as api:
        response = get_with_retries(api, "/flakyco/v1/availability", attempts=2)

    assert response.status_code == 503
    assert response.json() == {"error": "unavailable"}


def test_the_fourth_call_in_a_minute_is_rate_limited(imnot_session):
    # A rate limit is per endpoint, not per session, like a real API key: keep it to one test.
    imnot_session.set_payload("flakyco", "quotes", {"quote": 99})

    with httpx.Client(base_url=imnot_session.url, headers=imnot_session.headers) as api:
        statuses = [api.get("/flakyco/v1/quotes").status_code for _ in range(3)]
        limited = api.get("/flakyco/v1/quotes")

    assert statuses == [200, 200, 200]
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    assert limited.json()["error"] == "too_many_requests"
