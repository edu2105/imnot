# imnot

[![CI](https://github.com/edu2105/imnot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/edu2105/imnot/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/edu2105/imnot/branch/main/graph/badge.svg)](https://codecov.io/gh/edu2105/imnot)
[![PyPI version](https://badge.fury.io/py/imnot.svg)](https://badge.fury.io/py/imnot)

**A stand-in for the third-party APIs your code depends on. For development, and for every kind of test.**

Describe the API in one YAML file, or [import its OpenAPI document](https://github.com/edu2105/imnot/blob/main/docs/openapi.md), and point your code at imnot instead of the real thing. It works with any language, and it does the parts that are hard to fake: webhooks, polling jobs, OAuth, pagination, rate limits and failures.

![imnot demo: load the examples, upload an answer, run a polling flow and read the recorded requests](https://raw.githubusercontent.com/edu2105/imnot/main/docs/assets/demo.gif)

## Try it

```bash
pip install imnot       # Python 3.11+
imnot start
```

Run it in an empty folder: it keeps its files there. Then open http://localhost:8000/imnot/admin/ui and click **Load examples**.

With Docker: `docker run --rm -p 127.0.0.1:8000:8000 ghcr.io/edu2105/imnot`

## Your first mock

An API that prepares a report: you ask for it, it says "still running", and then you get it. Save this as `partners/reportco/partner.yaml`:

```yaml
partner: reportco            # the API you are mocking
datapoints:
  - name: report             # one thing it gives you
    pattern: polling         # how it behaves: ask, wait, get the result
    endpoints:
      - step: 1
        method: POST
        path: /reportco/reports
        response: {status: 202, generates_id: true, id_body_field: job_id}
      - step: 2
        method: GET
        path: /reportco/reports/{id}
        response:
          status: 200
          returns_payload: true
          pending: {times: 1, status: 202, body: {state: RUNNING}}
```

Stop imnot if it is still running (Ctrl+C) and run `imnot start` in the folder that contains `partners/`. In another terminal, choose the answer and use the API:

```bash
# What the report will say
curl localhost:8000/imnot/admin/reportco/report/payload -H "Content-Type: application/json" -d '{"rows": 1204}'

curl -X POST localhost:8000/reportco/reports      # {"job_id":"539d290b-…"}
curl localhost:8000/reportco/reports/<job_id>     # {"state":"RUNNING"}
curl localhost:8000/reportco/reports/<job_id>     # {"rows":1204}
```

## In your tests

With pytest there is nothing to start: `pip install imnot pytest`, and run `pytest` in the folder that contains `partners/`. Each test gets its own answers.

```python
import httpx

def test_report(imnot_session):
    imnot_session.set_payload("reportco", "report", {"rows": 7})
    api = imnot_session.base_url          # give this URL to your code

    job = httpx.post(f"{api}/reportco/reports").json()["job_id"]
    assert httpx.get(f"{api}/reportco/reports/{job}").json() == {"state": "RUNNING"}
    assert httpx.get(f"{api}/reportco/reports/{job}").json() == {"rows": 7}
```

Another language? See [Node, Java and others](https://github.com/edu2105/imnot/blob/main/docs/other-languages.md).

## What else it can do

- **Webhooks**, signed like Stripe, Slack, GitHub or your own format, and retried.
- **Failures on purpose:** timeouts, `503`, `429`, and then a recovery.
- **Rate limits:** answer `429` like the real API, or check that your code stays under the limit.
- **Invented data** that is consistent across every answer and webhook.
- **JSON and XML**, SOAP included.
- **A record of every request**, to check what your code sent.

Each one has a [recipe](https://github.com/edu2105/imnot/blob/main/docs/recipes/README.md): a mock and a test to copy.

**Not for you if** you want to record a real API and replay it, or the answers need custom logic.

**Before sharing it on a network,** set `IMNOT_ADMIN_KEY`: without it, anyone who reaches the port can change the mock.

## Learn more

[First mock, step by step](https://github.com/edu2105/imnot/blob/main/docs/first-mock.md) · [Recipes](https://github.com/edu2105/imnot/blob/main/docs/recipes/README.md) · [YAML reference](https://github.com/edu2105/imnot/blob/main/partners/README.md) · [pytest](https://github.com/edu2105/imnot/blob/main/docs/pytest.md) · [Running in CI](https://github.com/edu2105/imnot/blob/main/docs/ci.md) · [All the docs](https://github.com/edu2105/imnot/tree/main/docs) · [Changelog](https://github.com/edu2105/imnot/blob/main/CHANGELOG.md) · [Contributing](https://github.com/edu2105/imnot/blob/main/CONTRIBUTING.md)

The name is what the mock would tell you: *"I'm not the real API."*
