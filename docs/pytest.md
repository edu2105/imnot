# Using imnot from pytest

`pip install imnot` also installs a pytest plugin (`pip install pytest-imnot` gives you the same one). It starts imnot for the test run, gives every
test its own session, and stops the server at the end. No `conftest.py` needed.

```python
import httpx

def test_sync_sends_the_hotel(imnot_session):
    # 1. What the partner API should answer, for this test only
    imnot_session.set_payload("staylink", "reservation", {"reservationId": "R1", "status": "CONFIRMED"})

    # 2. Run your code against the mock (here, a plain request stands in for it)
    httpx.post(f"{imnot_session.url}/staylink/reservations", json={"hotel": "H1"}, headers=imnot_session.headers)

    # 3. Assert on what your code sent
    assert imnot_session.requests()[0]["json"] == {"hotel": "H1"}
```

Your code has to join the test's session. Pick what it can be configured with:

| Your code lets you set… | Give it |
|---|---|
| The base URL | `imnot_session.base_url` |
| The base URL and an API key, token or OAuth client secret | `imnot_session.url` and `imnot_session.api_key` |
| The base URL and headers on every request | `imnot_session.url` and `imnot_session.headers` |

So a vendor SDK works too, with no change to your code:

```python
stripe = StripeClient(imnot_session.api_key, base_addresses={"api": imnot_session.url})
```

## Setup

1. `pip install imnot` in the environment that runs your tests.
2. Have a `partners/` directory next to your `pytest.ini` / `pyproject.toml` (the pytest rootdir).
   `imnot init` creates one with three examples; [Your first mock](first-mock.md) explains the file.

In another place? Say where, relative to the rootdir:

```ini
# pytest.ini (or [tool.pytest.ini_options] in pyproject.toml)
[pytest]
imnot_partners_dir = tests/mocks/partners
```

## The two fixtures

### `imnot` (one per test run)

An [`ImnotClient`](#without-pytest) connected to a server the plugin started with
`python -m imnot start --stateless --strict` on a free local port. It starts when the first test
asks for it, so runs that do not use it pay nothing.

| | |
|---|---|
| `imnot.url` | Base URL of the mock, e.g. `http://127.0.0.1:53124` |
| `imnot.set_payload(partner, datapoint, data)` | Upload the **global** payload: what requests without a session header get |
| `imnot.get_payload(partner, datapoint)` | The current global payload |
| `imnot.requests(partner=None, datapoint=None, session=None, method=None, limit=50)` | The request journal, newest first |
| `imnot.clear_requests(session=None)` | Clear the journal, or one session's entries |
| `imnot.session(session_id=None)` | A new session (what `imnot_session` gives you) |
| `imnot.fire_webhook(partner, datapoint, url=None, payload=None, request_id=None)` | Send a `callback` datapoint's webhook now; returns what your service answered ([details](../partners/README.md#a-webhook-with-no-submit)) |
| `imnot.reset_faults()` | Reset every `fail.first_n` counter, for all tests |
| `imnot.rate_limits(partner=None, session=None)` | The [rate limit report](../partners/README.md#did-my-code-stay-within-the-limit) |
| `imnot.assert_within_rate_limits(partner=None, session=None)` | Fail if a limit was exceeded, or if nothing was counted |
| `imnot.reset_rate_limits(session=None)` | Start every rate limit again |
| `imnot.health()` | `GET /healthz` |

### `imnot_session` (one per test)

A fresh session, so tests do not see each other's payloads or requests, even in parallel.

| | |
|---|---|
| `imnot_session.url` | Same as `imnot.url` |
| `imnot_session.base_url` | The same server, with the session in the URL: `http://…/imnot/s/<id>` |
| `imnot_session.api_key` | `imnot_<id>`: a credential that carries the session |
| `imnot_session.headers` | `{"X-Imnot-Session": "<id>"}`: send them with every request |
| `imnot_session.id` | The session id |
| `imnot_session.set_payload(partner, datapoint, data)` | This test's payload. Call it once per datapoint the test touches |
| `imnot_session.use_global(partner, datapoint)` | Copy the global payload (or the `payloads/` file) into this session |
| `imnot_session.requests(partner=None, datapoint=None, method=None, limit=50)` | What was sent in this session, newest first |
| `imnot_session.create(partner, entity, variant=None, seed=None, **values)` | Make up a reservation, a rate… and put it in every payload that mentions it. Read it like a dict, change it with `.update(variant, **values)`. See [Generated data](../partners/README.md#generated-data-entities) |
| `imnot_session.fire_webhook(partner, datapoint, url=None, payload=None, request_id=None)` | Send the webhook with this session's payload |
| `imnot_session.assert_within_rate_limits(partner=None)` | Fail if this test's requests went over a [rate limit](../partners/README.md#rate-limiting), saying which, by how much and when |
| `imnot_session.rate_limits(partner=None)` | The report behind it |

Each entry of `requests()` is the one of [`GET /imnot/admin/requests`](admin-api.md#request-journal)
(`method`, `path`, `query`, `headers`, `body`, `status`, `partner`, `datapoint`…) plus `json`: the body
parsed as JSON, or `None` if it is empty or not JSON.

## Example: a webhook and invented data

A (fictional) hotel system, HarbourPMS, sends a webhook for each new reservation, and your service then asks its API for
the details, at most 5 times per second. This is the whole mock, in `partners/harbourpms/partner.yaml`:

```yaml
partner: harbourpms                # the API you are mocking
rate_limits:
  - {limit: 5, per: 1s, enforce: false}      # count, do not reject: the test checks it

datapoints:
  - name: reservation-created      # the webhook
    pattern: callback
    webhook:
      signature: {scheme: standard-webhooks, secret: whsec_c2VjcmV0}
  - name: reservation              # the details
    pattern: fetch
    endpoints:
      - method: GET
        path: /harbourpms/v1/reservations/{id}
        response: {status: 200, payload_by: id}

entities:
  reservation:                     # what a reservation looks like, and where it shows up
    values:
      id: "R-{{digits(8)}}"
      guest: "{{first_name}} {{last_name}}"
      nights: "{{int(1, 7)}}"
      check_in: "{{today(+10d)}}"
      check_out: "{{date(check_in, nights)}}"
      status: CONFIRMED
    payloads:
      reservation-created: {reservationId: "{{id}}"}
      reservation: {id: "{{id}}", guest: "{{guest}}", from: "{{check_in}}", to: "{{check_out}}", status: "{{status}}"}
    variants:
      cancelled: {status: CANCELLED}
```

And the test:

```python
def test_new_and_cancelled_reservation(imnot_session, my_service):
    # my_service is your code: it calls the API at imnot_session.base_url and listens for webhooks
    booking = imnot_session.create("harbourpms", "reservation")
    imnot_session.fire_webhook("harbourpms", "reservation-created", my_service.webhook_url)
    assert my_service.reservations[booking["id"]]["to"] == booking["check_out"]

    booking.update("cancelled")    # the same reservation, announced again
    imnot_session.fire_webhook("harbourpms", "reservation-created", my_service.webhook_url)
    assert my_service.reservations[booking["id"]]["status"] == "CANCELLED"

    imnot_session.assert_within_rate_limits()
```

The [full recipe](recipes/test_hotel_reservation_webhook.py) includes the service, with OAuth and signature checks.

## Things to know

- **A session does not fall back to the global payload.** A request in a session only
  gets payloads set in that session; anything else answers `404`, including datapoints that have a
  [`payloads/` file](../partners/README.md#payload-files). Either call
  `imnot_session.use_global(partner, datapoint)` for those, or call them outside the session.
  `oauth` and `static` datapoints have no payload and work in or out of a session.
- **Counters are per session.** `rate_limit` and `fail.first_n` start from zero in each test that uses
  `imnot_session`. Requests outside a session share theirs: `imnot.reset_rate_limits()` and
  `imnot.reset_faults()` start them again.
- **A broken `partner.yaml` fails the run**, with the validator's message. That is `--strict`: a mock
  that silently did not load would show up as confusing `404`s instead.
- **Your shell's `IMNOT_*` variables are not passed to the server** the plugin starts. An `imnot.toml`
  in the rootdir is read (for `[pagination]`, for example).
- **Server output** goes to a temporary file; its last lines are shown if the server fails to start.
- Tested on Linux and macOS.

## Using a server that is already running

Point the plugin at it and it starts nothing:

```bash
pytest --imnot-url http://localhost:8000      # or: IMNOT_URL=http://localhost:8000 pytest
```

If that server has an admin key, set `IMNOT_ADMIN_KEY` in the environment of the test run. This is
also the way to use a server running in Docker in CI ([ci.md](ci.md)).

## In parallel, with pytest-xdist

- **With `imnot_session`**, nothing to do: tests are isolated, whether each worker starts its own
  server (the default, about a second per worker) or all share one with `--imnot-url`.
- **With global payloads** (`imnot.set_payload`), do not share a server: tests on different workers
  would overwrite each other's payloads. Keep the default, one server per worker, and clear what one
  test leaves for the next:

  ```python
  @pytest.fixture(autouse=True)
  def clean_imnot(imnot):
      imnot.clear_requests()
      imnot.reset_faults()
      imnot.reset_rate_limits()
  ```

## Turning it off

The plugin adds `--imnot-url` and two ini options to pytest and does nothing else until a test asks
for a fixture. To disable it anyway: `pytest -p no:imnot`.

## Options

| Option | Default | |
|---|---|---|
| `--imnot-url` / `IMNOT_URL` | none | Use this server instead of starting one |
| `imnot_partners_dir` (ini) | `partners` | Partners directory, relative to the rootdir |
| `imnot_startup_timeout` (ini) | `15` | Seconds to wait for the server to answer `/healthz` |

## Without pytest

The fixtures hand out a small client you can use on its own (in `unittest`, a script, a notebook):

```python
from imnot.client import ImnotClient

with ImnotClient("http://localhost:8000", admin_key=None) as client:
    session = client.session("my-test")          # or client.session() for a random id
    session.set_payload("staylink", "reservation", {"reservationId": "R1"})
    ...                                          # run your code with session.base_url
    print(session.requests())
    session.delete()                             # drop the session's payloads
```

Admin calls that fail raise `imnot.client.ImnotError` with the status and the server's message.
