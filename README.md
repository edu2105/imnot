# imnot

[![CI](https://github.com/edu2105/imnot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/edu2105/imnot/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/edu2105/imnot/branch/main/graph/badge.svg)](https://codecov.io/gh/edu2105/imnot)
[![PyPI version](https://badge.fury.io/py/imnot.svg)](https://badge.fury.io/py/imnot)

**Mock the third-party APIs your integration tests depend on, including the async parts.**
Polling jobs, signed webhooks with retries, OAuth tokens, paginated lists and failures on purpose, described in one YAML file. Each test gets its own data, with no change to your code, so suites run in parallel against the same mock.

The name is what the mock would tell you: *"I'm not the real API."*

![imnot demo: load the examples, upload an answer, run a polling flow and read the recorded requests](https://raw.githubusercontent.com/edu2105/imnot/main/docs/assets/demo.gif)

## Quick start

```bash
docker run --rm -p 127.0.0.1:8000:8000 ghcr.io/edu2105/imnot
# open http://localhost:8000/imnot/admin/ui and click "Load examples"
```

Or without Docker (Python 3.11+):

```bash
pipx install imnot      # or: pip install imnot, in a virtualenv
imnot start             # same UI; `imnot init` first writes the examples as files you can edit
```

## An async API in 20 lines

Say your code asks a (fictional) StayLink API for a report: it submits a job, then polls until the report is ready. This is the whole mock, in `partners/staylink/partner.yaml`:

```yaml
partner: staylink                  # the API you are mocking
datapoints:
  - name: report                   # one resource of that API
    pattern: polling
    endpoints:
      - step: 1                    # submit: answers 202 with a new job id
        method: POST
        path: /staylink/reports
        response:
          status: 202
          generates_id: true
          id_body_field: job_id
      - step: 2                    # result: "still running" twice, then your payload
        method: GET
        path: /staylink/reports/{id}
        response:
          status: 200
          returns_payload: true
          pending:
            times: 2
            status: 202
            body: {state: RUNNING}
```

(Two words imnot uses everywhere: a **partner** is the external API you mock, a **datapoint** is one resource of it. More in [Your first mock in 5 minutes](https://github.com/edu2105/imnot/blob/main/docs/first-mock.md).)

Run `imnot start` next to `partners/`, tell the mock what the report looks like, and go through the flow (the comments are the status and body of each answer):

```bash
curl -X POST localhost:8000/imnot/admin/staylink/report/payload \
     -H "Content-Type: application/json" -d '{"rows": 1204, "file": "report-2026-11.csv"}'
# {"status":"ok","partner":"staylink","datapoint":"report"}

curl -X POST localhost:8000/staylink/reports -H "Content-Type: application/json" -d '{"month": "2026-11"}'
# 202  {"job_id":"539d290b-9b67-4e0d-8a03-69651d97dfbe"}

curl localhost:8000/staylink/reports/539d290b-9b67-4e0d-8a03-69651d97dfbe
# 202  {"state":"RUNNING"}
curl localhost:8000/staylink/reports/539d290b-9b67-4e0d-8a03-69651d97dfbe
# 202  {"state":"RUNNING"}
curl localhost:8000/staylink/reports/539d290b-9b67-4e0d-8a03-69651d97dfbe
# 200  {"rows":1204,"file":"report-2026-11.csv"}
```

## In a pytest suite

`pip install imnot` also installs a pytest plugin: it starts the mock for the test run and gives every test its own session. No `conftest.py`, nothing to start by hand.

```python
import httpx

def test_report_is_fetched_once_it_is_ready(imnot_session):
    # What StayLink should answer, for this test only
    imnot_session.set_payload("staylink", "report", {"rows": 1204})

    # Your code goes here; the base URL is all it needs
    api = httpx.Client(base_url=imnot_session.base_url)
    job_id = api.post("/staylink/reports", json={"month": "2026-11"}).json()["job_id"]
    statuses = [api.get(f"/staylink/reports/{job_id}").status_code for _ in range(3)]

    assert statuses == [202, 202, 200]  # still running twice, then the report
    assert imnot_session.requests(method="POST")[0]["json"] == {"month": "2026-11"}
```

More in [pytest fixtures and Python client](https://github.com/edu2105/imnot/blob/main/docs/pytest.md). Not on Python? Run the Docker image next to your tests: [Running in CI](https://github.com/edu2105/imnot/blob/main/docs/ci.md).

## What it is good at

- **Async flows are one block of YAML.** Submit-then-poll with "not ready yet" answers, webhooks that are signed and retried, token endpoints, paginated lists.
- **Webhooks your real verification code accepts.** Signed like Stripe, Slack, GitHub, Shopify or Standard Webhooks, or in your own format. Sent after a request or whenever the test says so, and the test sees what your service answered.
- **Data you do not have to write.** One call invents a reservation (or a rate, or a guest) and puts it in the webhook, the detail and the list, with the same id and dates that make sense. No demo reservation that is gone tomorrow.
- **Every test has its own data.** A session separates them, so tests run in parallel against the same mock and never see each other's answers. It travels in the base URL, the API key or a header, so it works with vendor SDKs too.
- **Reproduce the bug from the support ticket.** Upload the exact response the real API gave, while the mock is running, and run your code against it.
- **The API can misbehave on purpose.** Slow answers, a `503` on the first calls and then a recovery, rate limits, validation errors shaped like the real ones.
- **Know if your code respects the partner's rate limit.** Declare the limit (per second, per day, per hotel, by weight…) and one assertion tells you the peak and who went over. Or have the mock enforce it with `429`s.
- **You can assert on what your code sent.** Every request to the mock is recorded, with its body and headers (secrets redacted).

Each of these as a YAML file with a passing test: [recipes](https://github.com/edu2105/imnot/blob/main/docs/recipes/README.md).

## Where it doesn't fit

- **You want a mock generated from an OpenAPI spec.** There is no import; you write the YAML or fill in the Builder.
- **You want to record a real API and replay it.** There is no proxy or record mode.
- **The API speaks XML or SOAP.** Responses are JSON only.
- **The answer must depend on the request's content.** imnot picks the answer by endpoint and session, not by matching on the body.
- **You need several replicas.** State lives in one process; run one instance per team or per test run. There is no TLS either: put a reverse proxy in front.

## Admin UI

The UI in the GIF is at `/imnot/admin/ui`: browse partners, upload payloads, run a flow, manage sessions, and create or edit a partner in a form (the Builder) instead of writing YAML.

![The Builder: a partner as a form](https://raw.githubusercontent.com/edu2105/imnot/main/docs/assets/builder.png)

With no `IMNOT_ADMIN_KEY` set (the default), the UI and the whole admin API are open to anyone who can reach the port. Set a key before exposing imnot beyond your machine, and the UI will ask for it.

## Learn more

| Topic | Doc |
|-------|-----|
| Your first mock in 5 minutes | [docs/first-mock.md](https://github.com/edu2105/imnot/blob/main/docs/first-mock.md) |
| Recipes: signed webhook, async export, OAuth + cursor pagination, failures | [docs/recipes](https://github.com/edu2105/imnot/blob/main/docs/recipes/README.md) |
| The six patterns (`oauth`, `static`, `fetch`, `polling`, `callback`, `paginated`) | [docs/patterns.md](https://github.com/edu2105/imnot/blob/main/docs/patterns.md) |
| pytest fixtures & Python client | [docs/pytest.md](https://github.com/edu2105/imnot/blob/main/docs/pytest.md) |
| Running in CI (GitHub Actions, testcontainers) | [docs/ci.md](https://github.com/edu2105/imnot/blob/main/docs/ci.md) |
| Partner YAML reference | [partners/README.md](https://github.com/edu2105/imnot/blob/main/partners/README.md) |
| Admin API reference | [docs/admin-api.md](https://github.com/edu2105/imnot/blob/main/docs/admin-api.md) |
| CLI & configuration | [docs/cli.md](https://github.com/edu2105/imnot/blob/main/docs/cli.md) |
| Docker & deployment | [docs/deployment.md](https://github.com/edu2105/imnot/blob/main/docs/deployment.md) |
| Load Test | [docs/load-test.md](https://github.com/edu2105/imnot/blob/main/docs/load-test.md) |
| Contributing | [CONTRIBUTING.md](https://github.com/edu2105/imnot/blob/main/CONTRIBUTING.md) |

## Writing the YAML with an AI assistant

Paste this into your assistant, with a description of the endpoints or an OpenAPI spec:

```
I use imnot to mock external APIs for integration testing.
Generate a partner.yaml file in imnot format for [service name].
Schema reference: https://github.com/edu2105/imnot/blob/main/partners/README.md
Endpoints to mock: [describe them, or paste an OpenAPI spec]
Output only the YAML — no code, no explanation.
```

Check the result with `imnot validate` before starting.
