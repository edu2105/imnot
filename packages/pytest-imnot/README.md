# pytest-imnot

**Test your code against a mock of the third-party APIs it calls, over real HTTP.**

`pytest-imnot` starts [imnot](https://github.com/edu2105/imnot) for the test run and gives each test its own session.
You describe the API in a YAML file, and your code only needs another base URL. It covers what is hard to fake with
patched functions: webhooks, polling jobs, OAuth tokens, paginated lists, rate limits and failures.

```bash
pip install pytest-imnot
```

## Example: does my code retry?

HarbourPMS is a fictional hotel system. Its mock fails the first call with a `503`, in
`partners/harbourpms/partner.yaml`:

```yaml
partner: harbourpms
datapoints:
  - name: reservation
    pattern: fetch
    endpoints:
      - method: GET
        path: /harbourpms/v1/reservations/{id}
        fail: {status: 503, first_n: 1}
        response: {status: 200, payload_by: id}
```

The code to test, in `my_client.py`:

```python
import httpx

def guest_name(base_url, reservation_id):
    for _ in range(3):
        response = httpx.get(f"{base_url}/harbourpms/v1/reservations/{reservation_id}")
        if response.status_code != 503:
            break
    return response.raise_for_status().json()["guest"]
```

And the test, in `test_my_client.py`:

```python
from my_client import guest_name

def test_retries_when_the_partner_is_down(imnot_session):
    imnot_session.set_payload("harbourpms", "reservation", {"R1": {"guest": "Ana Lee"}})

    assert guest_name(imnot_session.base_url, "R1") == "Ana Lee"
    assert [call["status"] for call in imnot_session.requests()] == [200, 503]  # newest first
```

No `conftest.py` and no server to start. Tests do not see each other's answers, so they can run in parallel with
`pytest-xdist`.

## Start from what you have

- **The API has an OpenAPI or Swagger document:** `imnot import openapi partner-api.yaml` writes the mock.
- **Nothing yet:** `imnot init` writes three example APIs to look at and change.

## What else a test can do

| | |
|---|---|
| `imnot_session.fire_webhook(...)` | Send your code a signed webhook |
| `imnot_session.create(...)` | Make up a reservation, an order… that is the same in the webhook, the detail and the list |
| `imnot_session.assert_within_rate_limits()` | Fail if your code called faster than the API allows |
| `imnot_session.requests()` | Every request your code sent: body, headers, answer |

- [All the fixtures and options](https://github.com/edu2105/imnot/blob/main/docs/pytest.md)
- [Recipes](https://github.com/edu2105/imnot/blob/main/docs/recipes/README.md): signed webhooks, OAuth, export jobs, rate limits
- [How to write the YAML](https://github.com/edu2105/imnot/blob/main/partners/README.md)

This package has no code of its own: it installs `imnot`, which includes the plugin. If you already have `imnot`, you
do not need it. Tested on Linux and macOS, Python 3.11 to 3.13.
