"""Recipe: an API behind an OAuth token, with a list you read page by page with a cursor.

Mock: partners/ratesync/partner.yaml. `fetch_all_rates` stands in for your code.
"""

import httpx


def fetch_all_rates(api: httpx.Client, page_size: int = 2) -> list[dict]:
    """Get a token, then follow the cursor until the last page."""
    token = api.post("/ratesync/oauth/token", data={"grant_type": "client_credentials"}).json()
    auth = {"Authorization": f"{token['token_type']} {token['access_token']}"}
    rates, cursor = [], None
    while True:
        params = {"limit": page_size} | ({"cursor": cursor} if cursor else {})
        page = api.get("/ratesync/v1/rates", params=params, headers=auth).json()
        rates += page["data"]
        cursor = page["next_cursor"]
        if not page["has_more"]:
            return rates


def test_every_page_is_read(imnot_session):
    # A paginated payload is the whole list; the mock slices it per request
    rates = [{"id": f"RATE-{n}", "amount": 100 + n} for n in range(1, 6)]
    imnot_session.set_payload("ratesync", "rates", rates)

    with httpx.Client(base_url=imnot_session.url, headers=imnot_session.headers) as api:
        assert fetch_all_rates(api, page_size=2) == rates

    # 5 rates in pages of 2: three list requests, the last two with a cursor
    pages = imnot_session.requests(datapoint="rates")
    assert len(pages) == 3
    assert ["cursor=" in page["query"] for page in reversed(pages)] == [False, True, True]


def test_a_request_without_the_token_is_rejected(imnot_session):
    imnot_session.set_payload("ratesync", "rates", [])

    response = httpx.get(f"{imnot_session.url}/ratesync/v1/rates", headers=imnot_session.headers)

    assert response.status_code == 401
    assert response.json()["error"] == "invalid_token"
