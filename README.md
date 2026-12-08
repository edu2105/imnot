# imnot

<p align="center">
  <img src="assets/imnot-logo.svg" alt="imnot — stateful API mock server" width="400" height="300"/>
</p>

[![CI](https://github.com/edu2105/imnot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/edu2105/imnot/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/edu2105/imnot/branch/main/graph/badge.svg)](https://codecov.io/gh/edu2105/imnot)
[![PyPI version](https://badge.fury.io/py/imnot.svg)](https://badge.fury.io/py/imnot)

**YAML in. Mock server out.** Define external APIs in a single file, run `imnot start`, and get a fully functional local mock server — stateful flows, session isolation, and an Admin UI included. No code required.

<!-- Screenshot: add assets/admin-ui.png once available -->

---

## Why imnot?

- **Zero code.** One YAML file per external API. No JVM, no framework, no boilerplate.
- **Stateful, not just stubbed.** OAuth, polling, callbacks, paginated lists, and per-test session isolation — all modeled in YAML.
- **Validation-aware.** Declare field rules in YAML — imnot rejects malformed requests with realistic 422 errors before returning a mock response.
- **Rate-limit aware.** Declare a `requests_per_minute` ceiling on `fetch` endpoints (and on `paginated` endpoints using the DRF-style `page_number_url` pagination) — imnot enforces it with a token bucket and returns realistic `429` responses with a `Retry-After` header.
- **Echoes the request.** `{{path.id}}`, `{{body.x}}` or `{{request_id}}` inside a response or callback payload, so callbacks can be correlated with their submit.
- **Fails on demand.** `delay_ms` and `fail: {status, first_n}` on any endpoint simulate a slow or flaky partner, to test timeouts and retries.
- **Records what your integration sent.** Every request to a mock route lands in a journal (`GET /imnot/admin/requests`, secrets redacted), so a test can assert the exact body and headers your code produced.
- **Ships with your tests.** Partner definitions — and, optionally, their payloads as `payloads/<datapoint>.json` — are version-controlled alongside the integration they test and run anywhere Docker runs.
- **Runs in a container with no storage.** `--stateless --strict`: read-only filesystem, logs on stdout, and a broken partner stops the rollout. One instance per team, each with its own partners and key. See [docs/deployment.md](docs/deployment.md).

---

## Quick start

Requires Python 3.11+.

```bash
pipx install imnot
imnot init
imnot start
```

> `pipx` installs CLI tools into isolated environments. Alternatively: `pip install imnot` inside an existing virtual environment.

`imnot init` creates a `partners/` directory with three working example partners that cover all six patterns: `staylink` (oauth + polling), `bookingco` (static + fetch) and `ratesync` (callback + paginated, with example payloads in `payloads/`, so it answers right away). Edit or replace them whenever you're ready.

Or skip `imnot init`: `imnot start` alone opens an empty Admin UI where you create your first partner or load the examples.

---

## Patterns

| Pattern | What it mocks |
|---------|--------------|
| `oauth` | Client-credentials token endpoint — returns a standard JWT |
| `static` | Any fixed-response endpoint — health checks, custom auth, lookup tables |
| `fetch` | Synchronous GET that returns an uploaded payload |
| `polling` | N-step async flow: submit → status check(s) → fetch result |
| `callback` | Webhook simulation — imnot fires the outbound call after receiving a submit |
| `paginated` | Paginated list endpoints (offset/limit, cursor, or page-number) sliced from an uploaded array at request time |

All `fetch`, `polling`, and `paginated` endpoints support `X-Imnot-Session` for per-test isolation — parallel test runs stay independent. One session can hold payloads for several datapoints: upload each one with the same `X-Imnot-Session` header.

→ [Full pattern reference with YAML examples](docs/patterns.md)

---

## Admin UI

imnot ships an embedded Admin UI at `GET /imnot/admin/ui`. No setup required — it's enabled by default. With no `IMNOT_ADMIN_KEY` set (the default), the UI and the whole admin API are open to anyone who can reach the port; set a key before exposing imnot beyond your machine, and the UI will ask for it.

From the browser you can:

- Browse loaded partners and their datapoints
- Create and edit partners without writing YAML (Builder), and download them as `partner.yaml`
- Upload and inspect payloads (global or session-scoped)
- Run end-to-end endpoint tests — including full polling flows
- Manage active sessions
- Hot-reload YAML without restarting the server
- Run load tests against any HTTP endpoint (standalone or partner-bound)

→ [Load Test reference](docs/load-test.md)

---

## AI-ready

Don't want to write the YAML yourself? Paste one of these into Claude, ChatGPT, or your AI assistant:

**From a description:**
```
I use imnot to mock external APIs for integration testing.
Generate a partner.yaml file in imnot format for [service name].
Schema reference: https://github.com/edu2105/imnot/blob/main/partners/README.md
Endpoints to mock: [describe them]
Output only the YAML — no code, no explanation.
```

**From an OpenAPI spec:**
```
I use imnot to mock external APIs for integration testing.
Convert this OpenAPI spec into a partner.yaml file in imnot format.
Schema: https://github.com/edu2105/imnot/blob/main/partners/README.md
Output only the YAML — no code, no explanation.
[paste your spec here]
```

---

## Learn more

| Topic | Doc |
|-------|-----|
| Your first mock in 5 minutes | [docs/first-mock.md](docs/first-mock.md) |
| Pattern reference | [docs/patterns.md](docs/patterns.md) |
| Admin API reference | [docs/admin-api.md](docs/admin-api.md) |
| pytest fixtures & Python client | [docs/pytest.md](docs/pytest.md) |
| Running in CI (GitHub Actions, testcontainers) | [docs/ci.md](docs/ci.md) |
| Load Test | [docs/load-test.md](docs/load-test.md) |
| CLI & configuration | [docs/cli.md](docs/cli.md) |
| Docker & deployment | [docs/deployment.md](docs/deployment.md) |
| Partner YAML schema | [partners/README.md](partners/README.md) |
| Contributing | [CONTRIBUTING.md](CONTRIBUTING.md) |

---

## Limitations

- **JSON only** — response bodies are always JSON, no XML support.
- **One replica per instance** — state lives in each process; scale with one instance per team, not replicas.
- **Admin UI** — desktop layout only; no mobile breakpoints.
- **No native TLS** — use a reverse proxy (Nginx, Caddy) to terminate HTTPS.
