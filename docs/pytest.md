# Using imnot from pytest

`pip install imnot` also installs a pytest plugin. It starts imnot for the test run, gives every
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

Your code needs two things from the fixture: the base URL (`imnot_session.url`) and the session
header (`imnot_session.headers`, i.e. `{"X-Imnot-Session": "<id>"}`) on every request it makes.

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
| `imnot.reset_faults()` | Reset every `fail.first_n` counter, for all tests |
| `imnot.health()` | `GET /healthz` |

### `imnot_session` (one per test)

A fresh session, so tests do not see each other's payloads or requests, even in parallel.

| | |
|---|---|
| `imnot_session.url` | Same as `imnot.url` |
| `imnot_session.headers` | `{"X-Imnot-Session": "<id>"}`: send them with every request |
| `imnot_session.id` | The session id |
| `imnot_session.set_payload(partner, datapoint, data)` | This test's payload. Call it once per datapoint the test touches |
| `imnot_session.use_global(partner, datapoint)` | Copy the global payload (or the `payloads/` file) into this session |
| `imnot_session.requests(partner=None, datapoint=None, method=None, limit=50)` | What was sent with this session's header, newest first |

Each entry of `requests()` is the one of [`GET /imnot/admin/requests`](admin-api.md#request-journal)
(`method`, `path`, `query`, `headers`, `body`, `status`, `partner`, `datapoint`…) plus `json`: the body
parsed as JSON, or `None` if it is empty or not JSON.

## Things to know

- **A session does not fall back to the global payload.** A request with the session header only
  gets payloads set in that session; anything else answers `404`, including datapoints that have a
  [`payloads/` file](../partners/README.md#payload-files). Either call
  `imnot_session.use_global(partner, datapoint)` for those, or leave the header out for them.
  `oauth` and `static` datapoints have no payload and work with or without the header.
- **Some state is shared by the whole run.** `rate_limit` buckets are per endpoint, not per session:
  two tests that both expect a `429` can affect each other. `imnot.reset_faults()` resets the
  counters of every session. A new session already starts its `fail.first_n` counters at zero, so
  `imnot_session` rarely needs it.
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
also the way to go with `pytest-xdist` (otherwise each worker starts its own server, which works but
costs a second per worker), and for a server running in Docker in CI ([ci.md](ci.md)).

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
    ...                                          # run your code with session.headers
    print(session.requests())
    session.delete()                             # drop the session's payloads
```

Admin calls that fail raise `imnot.client.ImnotError` with the status and the server's message.
