# imnot

[![CI](https://github.com/edu2105/imnot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/edu2105/imnot/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/edu2105/imnot/branch/main/graph/badge.svg)](https://codecov.io/gh/edu2105/imnot)
[![PyPI version](https://badge.fury.io/py/imnot.svg)](https://badge.fury.io/py/imnot)

**A stand-in for the third-party APIs your code depends on. For development, and for every kind of test.**

imnot runs a mock of the partner's API that behaves like the real one, including the parts that are hard to fake: webhooks, polling jobs, OAuth tokens, paginated lists, rate limits and failures on purpose. You describe the API in one YAML file, or [import its OpenAPI document](https://github.com/edu2105/imnot/blob/main/docs/openapi.md). Your code only needs another base URL, in any language.

| Use it for | What you get |
|------------|--------------|
| **Local development** | Work offline, with no credentials, and before the partner gives you access |
| **Testing your API client** | Real HTTP requests and responses, instead of patched functions |
| **Integration tests** | Each test sets its own answers, and they run in parallel |
| **End-to-end and smoke tests** | Your whole application runs against it, in CI or in a staging environment, with fresh data each time |
| **Failures you cannot ask the partner for** | Timeouts, `503`, `429`, unexpected answers, repeated webhooks |
| **Checking what your code sends** | Every request is recorded: assert on the body, the headers and the partner's rate limit |
| **Load tests** | Put your system under load without touching the partner's sandbox |
| **Manual testing, demos and support** | Choose what the partner answers from a web UI, or replay the answer from a bug report |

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

Have the partner's OpenAPI or Swagger document? This is the whole mock, ready to edit:

```bash
imnot import openapi partner-api.yaml      # a file or a URL; --only '/reservations*' for a part of it
```

## Example: a test with a webhook and invented data

A (fictional) hotel system, HarbourPMS, sends a webhook for each new reservation, and your service then asks its API for the details, at most 5 times per second. This is the whole mock, in `partners/harbourpms/partner.yaml`:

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

And the test. `pip install imnot` also installs a pytest plugin: it starts the mock for the test run and gives every test its own data. No `conftest.py` for imnot, nothing to start by hand.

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

The [full recipe](https://github.com/edu2105/imnot/blob/main/docs/recipes/test_hotel_reservation_webhook.py) includes the service, with OAuth and signature checks. More about the fixtures: [pytest and Python client](https://github.com/edu2105/imnot/blob/main/docs/pytest.md).

(Two words imnot uses everywhere: a **partner** is the external API you mock, a **datapoint** is one resource of it. More in [Your first mock in 5 minutes](https://github.com/edu2105/imnot/blob/main/docs/first-mock.md).)

## From any language: an async API with curl

imnot is an HTTP server, so your code can be in any language. Say it asks a (fictional) StayLink API for a report: it submits a job, then polls until the report is ready. In `partners/staylink/partner.yaml`:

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

To run it next to your tests, in GitHub Actions or with testcontainers: [Running in CI](https://github.com/edu2105/imnot/blob/main/docs/ci.md).

## What it is good at

- **Webhooks your real verification code accepts.** Signed like Stripe, Slack, GitHub, Shopify or Standard Webhooks, or in your own format. Sent after a request or whenever the test says so, retried when your endpoint fails, and the test sees what it answered.
- **Async flows in one block of YAML.** Submit-then-poll with "not ready yet" answers, token endpoints, paginated lists.
- **Data that agrees with itself.** One call invents a reservation (or a rate, or a guest) and puts it in every answer that mentions it, with dates that make sense. Give any value yourself, or repeat a failed run with its seed.
- **Rate limits, both ways.** Per second or per day, per hotel or per credential, by weight, by concurrency… Have the mock answer `429` like the partner, or only count and report the peak and every request that went over.
- **Every test has its own data.** Tests run in parallel against the same mock and never see each other's answers. The session travels in the base URL, the API key or a header, so it works with vendor SDKs too.
- **The API can misbehave on purpose.** Slow answers, a `503` on the first calls and then a recovery, validation errors shaped like the real ones.
- **Reproduce the bug from the support ticket.** Upload the exact response the real API gave, while the mock is running, and run your code against it.
- **XML too.** Paste an XML answer where the JSON would go. The mock reads XML requests as well, SOAP included.
- **You can assert on what your code sent.** Every request to the mock is recorded, with its body and headers (secrets redacted).

[Recipes](https://github.com/edu2105/imnot/blob/main/docs/recipes/README.md) for the usual cases, each one a YAML file with a passing test.

## Where it doesn't fit

- **You want to record a real API and replay it.** There is no proxy or record mode.
- **You want the mock made from a WSDL, or one SOAP URL with many operations.** XML answers, requests and webhooks work, but one endpoint gives one answer.
- **The answer must depend on the request's content.** imnot picks the answer by endpoint and session, not by matching on the body.
- **You need several replicas.** State lives in one process; run one instance per team or per test run. There is no TLS either: put a reverse proxy in front.

## Admin UI

The UI in the GIF is at `/imnot/admin/ui`: browse partners, upload payloads, run a flow, manage sessions, and create or edit a partner in a form (the Builder) instead of writing YAML. Generated data and the newer rate limit options are YAML only for now; the Builder keeps them when it saves.

![The Builder: a partner as a form](https://raw.githubusercontent.com/edu2105/imnot/main/docs/assets/builder.png)

With no `IMNOT_ADMIN_KEY` set (the default), the UI and the whole admin API are open to anyone who can reach the port. Set a key before exposing imnot beyond your machine, and the UI will ask for it.

## Learn more

| Topic | Doc |
|-------|-----|
| Your first mock in 5 minutes | [docs/first-mock.md](https://github.com/edu2105/imnot/blob/main/docs/first-mock.md) |
| From an OpenAPI or Swagger document | [docs/openapi.md](https://github.com/edu2105/imnot/blob/main/docs/openapi.md) |
| Recipes: webhooks, XML, invented reservations, rate limits, async export, OAuth + pagination, failures | [docs/recipes](https://github.com/edu2105/imnot/blob/main/docs/recipes/README.md) |
| The six patterns (`oauth`, `static`, `fetch`, `polling`, `callback`, `paginated`) | [docs/patterns.md](https://github.com/edu2105/imnot/blob/main/docs/patterns.md) |
| pytest fixtures & Python client | [docs/pytest.md](https://github.com/edu2105/imnot/blob/main/docs/pytest.md) |
| Node, Java and other languages | [docs/other-languages.md](https://github.com/edu2105/imnot/blob/main/docs/other-languages.md) |
| Running in CI (GitHub Actions, testcontainers) | [docs/ci.md](https://github.com/edu2105/imnot/blob/main/docs/ci.md) |
| Generated data (`entities:`) | [partners/README.md#generated-data-entities](https://github.com/edu2105/imnot/blob/main/partners/README.md#generated-data-entities) |
| Rate limits, enforced or checked | [partners/README.md#rate-limiting](https://github.com/edu2105/imnot/blob/main/partners/README.md#rate-limiting) |
| Partner YAML reference | [partners/README.md](https://github.com/edu2105/imnot/blob/main/partners/README.md) |
| Admin API reference | [docs/admin-api.md](https://github.com/edu2105/imnot/blob/main/docs/admin-api.md) |
| CLI & configuration | [docs/cli.md](https://github.com/edu2105/imnot/blob/main/docs/cli.md) |
| Docker & deployment | [docs/deployment.md](https://github.com/edu2105/imnot/blob/main/docs/deployment.md) |
| Load Test | [docs/load-test.md](https://github.com/edu2105/imnot/blob/main/docs/load-test.md) |
| What changed in each version | [CHANGELOG.md](https://github.com/edu2105/imnot/blob/main/CHANGELOG.md) |
| Contributing | [CONTRIBUTING.md](https://github.com/edu2105/imnot/blob/main/CONTRIBUTING.md) |

## Writing the YAML with an AI assistant

With an OpenAPI document, [import it](https://github.com/edu2105/imnot/blob/main/docs/openapi.md) first. When there are only web pages or a PDF, paste this into your assistant:

```
I use imnot to mock external APIs for integration testing.
Generate a partner.yaml file in imnot format for [service name].
Schema reference: https://github.com/edu2105/imnot/blob/main/partners/README.md
Endpoints, webhooks and rate limits to mock: [paste the documentation]
Add an entities: block that generates the main objects, with the same ids in every payload.
Output only the YAML — no code, no explanation.
```

Check the result with `imnot validate` before starting.
