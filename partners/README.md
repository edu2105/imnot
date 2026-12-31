# Partner YAML Authoring Guide

This guide is the full reference for imnot partner definitions. You do not need to read it all:

- **Writing your first mock?** Start with [Your first mock in 5 minutes](../docs/first-mock.md), then come back for the pattern you need.
- **Is there an OpenAPI document?** [Import it](../docs/openapi.md) and start from the result.
- **Looking something up?** Jump to the pattern ([Patterns](#patterns)) or the feature (validation, failures, rate limits) in question.
- **Generating YAML with an AI assistant?** Give it this whole file; see [the guidance at the end](#guidance-for-ai-assisted-yaml-generation).

Two words used everywhere: a **partner** is the external API you are mocking; a **datapoint** is one resource of that API (reservations, a token), with its own answer and URLs.

---

## What is a partner definition?

A partner definition is a YAML file that tells imnot how to mock an external API.
imnot reads it at startup and dynamically registers HTTP endpoints — no code changes required.

Each partner lives in its own subdirectory:

```
partners/
└── {partner-name}/
    ├── partner.yaml        ← the definition (required)
    └── payloads/           ← optional: <datapoint>.json or .xml files loaded as global payloads
```

See [Payload files](#payload-files) for how `payloads/` is loaded.

---

## Top-level structure

```yaml
partner: <string>           # unique identifier — letters, digits, hyphens, underscores only; max 64 chars (e.g. "staylink", "bookingco")
description: <string>       # human-readable description of the partner

datapoints:                 # list of one or more datapoints (see below)
  - ...
```

| Field | Required | Notes |
|-------|----------|-------|
| `partner` | Yes | Used in admin URLs: `/imnot/admin/{partner}/...`; must match `^[a-zA-Z0-9_-]{1,64}$` |
| `description` | No | Shown in `GET /imnot/admin/partners` |
| `datapoints` | Yes | At least one required |
| `rate_limits` | No | Limits shared by all the partner's endpoints, see [Rate limiting](#rate-limiting) |
| `entities` | No | Invented data for the payloads, see [Generated data](#generated-data-entities) |

---

## Datapoints

A datapoint represents one logical capability of the partner API — a resource or
operation that has its own payload and can be mocked independently.

```yaml
datapoints:
  - name: <string>          # unique within the partner, lowercase (e.g. "reservation", "token")
    description: <string>   # human-readable
    pattern: <string>       # interaction pattern — see Patterns section
    endpoints:              # list of HTTP endpoints that implement this datapoint
      - ...
```

| Field | Required | Notes |
|-------|----------|-------|
| `name` | Yes | Used in admin URLs: `/imnot/admin/{partner}/{name}/...` |
| `description` | No | |
| `pattern` | Yes | Must be one of: `oauth`, `polling`, `static`, `fetch`, `callback`, `paginated` |
| `endpoints` | Yes | At least one required, except in a `callback` datapoint with a [`webhook:`](#a-webhook-with-no-submit) block |
| `webhook` | No | `callback` only: a webhook the partner sends on its own |

**Rule:** one datapoint = one payload stored. If two API resources need separate
payloads, define them as separate datapoints.

---

## Endpoints

Each endpoint maps to one HTTP route registered by imnot.

```yaml
endpoints:
  - method: <string>        # HTTP verb: GET, POST, HEAD, PUT, PATCH, DELETE
    path: <string>          # URL path, may contain {id} placeholder
    step: <int>             # polling pattern only: step number (1, 2, 3, ...)
    response:               # response configuration (fields vary by pattern)
      status: <int>
      ...
    validate:               # optional; see Request validation section
      body:
        <field>: {required: true, type: string}
      query:
        <param>: {required: true, type: integer, min: 1}
      headers:
        <header>: {required: true, pattern: '^prefix-'}
```

| Field | Required | Notes |
|-------|----------|-------|
| `method` | Yes | Case-insensitive, stored as uppercase |
| `path` | Yes | Leading `/` required. Use `{id}` for dynamic segments. imnot's own paths are reserved: `/healthz`, `/imnot/*`, `/docs`, `/redoc`, `/openapi.json` |
| `step` | Polling only | A whole number, different for every endpoint of the datapoint |
| `response` | Yes | At minimum must contain `status` |
| `validate` | No | Request validation rules — see [Request validation](#request-validation) section |
| `match` | No | Which requests it answers, when several endpoints share the path — see [One URL for several messages](#one-url-for-several-messages-match) |
| `delay_ms` | No | Add latency to every response of this endpoint — see [Failures and latency](#failures-and-latency) |
| `fail` | No | Return a simulated error instead of the normal response — see [Failures and latency](#failures-and-latency) |
| `rate_limit` | No | One or more limits, enforced or only checked — see [Rate limiting](#rate-limiting) section |
| `rate_limit_cost` | No | How much a request weighs in the rules with `unit: cost` (default 1) |

---

## Patterns

A pattern defines the interaction model between the consumer and the mock.
Choose the pattern that matches how the real partner API behaves.

---

### Pattern: `oauth`

**Use when:** the partner uses a standard OAuth 2.0 client-credentials token endpoint that
returns a JWT-shaped response (`access_token`, `token_type`, `expires_in`).

**How it works:** imnot returns a static JWT-shaped response. No payload storage involved.
The `access_token` value is always the same stable token — integration test systems only need
a non-empty Bearer token to proceed.

**If the partner returns custom fields** (e.g. `my_custom_token`, `session_token`) that don't
fit the standard shape, use the `static` pattern with a `body:` block instead.

**Required endpoints:** exactly one `POST` endpoint.

**Response config fields:**

| Field | Required | Default | Description |
|-------|----------|---------|-------------|
| `status` | No | `200` | HTTP status code |
| `token_type` | No | `Bearer` | Value of `token_type` in the response body |
| `expires_in` | No | `3600` | Value of `expires_in` in the response body |

**Example:**

```yaml
- name: token
  description: OAuth 2.0 client credentials token endpoint
  pattern: oauth
  endpoints:
    - method: POST
      path: /oauth/token
      response:
        status: 200
        token_type: Bearer
        expires_in: 3600
```

**Response body returned to consumer:**
```json
{
  "access_token": "<static-jwt>",
  "token_type": "Bearer",
  "expires_in": 3600
}
```

---

### Pattern: `static`

**Use when:** the endpoint always returns a fixed JSON body regardless of input.
Use for non-standard auth endpoints, health checks, or any endpoint with a fully known fixed response.

**How it works:** imnot returns exactly what is defined under `response.body` (and `response.headers`, if set). No payload storage.
The response body and headers can be updated without restarting the server: edit the YAML and call
`POST /imnot/admin/reload`.

**Response config fields:**

| Field | Required | Description |
|-------|----------|-------------|
| `status` | Yes | HTTP status code |
| `body` | Yes, except with `204` or `304` | JSON body to return verbatim (object, array or scalar), or [XML](#xml-and-other-text) |
| `headers` | No | Response headers, e.g. `{X-Partner-Version: "2"}`. Values are sent as strings |

**Example — non-standard token endpoint:**

```yaml
- name: token
  pattern: static
  endpoints:
    - method: POST
      path: /bookingco/auth/token
      response:
        status: 200
        body:
          token: "static-token-replace-in-real-use"
          my_custom_field: "some-value"
```

**Example — custom token response with non-standard fields** (use this instead of `oauth`):

```yaml
- name: token
  pattern: static
  endpoints:
    - method: POST
      path: /partner/connect/token
      response:
        status: 200
        body:
          access_token: "my-stable-token"
          session_key: "abc123"
          expires_at: 9999999999
```

---

### Pattern: `fetch`

**Use when:** the endpoint is a synchronous GET that returns the stored payload for the datapoint.

**How it works:** consumer uploads a payload via the admin API, then GET returns it.
Supports session isolation via `X-Imnot-Session`.

**Required endpoints:** one or more, usually a single `GET` (any method works).

**Response config fields:**

| Field | Required | Description |
|-------|----------|-------------|
| `status` | No | HTTP status code (default `200`) |
| `headers` | No | Response headers, e.g. `{Content-Type: text/xml}` |
| `payload_by` | No | Name of a path parameter. The payload becomes a map and each value of that parameter gets its own entry (see below) |

**Example:**

```yaml
- name: charges
  pattern: fetch
  endpoints:
    - method: GET
      path: /bookingco/v1/charges
      response:
        status: 200
```

**Example — a different response per id (`payload_by`):**

```yaml
- name: reservation
  pattern: fetch
  endpoints:
    - method: GET
      path: /bookingco/v1/reservations/{id}
      response:
        status: 200
        payload_by: id
```

Upload one map instead of one route per reservation:

```bash
curl -X POST http://localhost:8000/imnot/admin/bookingco/reservation/payload \
  -H "Content-Type: application/json" \
  -d '{"RES-1": {"guest": "Ana", "nights": 2}, "RES-2": {"guest": "Leo", "nights": 5}}'
```

`GET /bookingco/v1/reservations/RES-2` returns `{"guest": "Leo", "nights": 5}`; an id with no entry
returns `404`. Works the same with session payloads and with `payloads/reservation.json`.

---

### Pattern: `polling`

**Use when:** the partner API is asynchronous — the consumer submits a request and later
fetches the result, with any number of steps in between.

**How it works:** steps are defined as an ordered list in YAML. Behavior is opt-in via
two response-level flags. Every status step responds as completed right away, unless it has
a [`pending:`](#pending-responses-status-and-fetch-steps) block.

**Required endpoints:** two or more, each with a `step` number.

#### Response flags

| Flag | Step type | Behavior |
|------|-----------|----------|
| `generates_id: true` | Submit | Generate UUID, persist to store, deliver via header or body |
| `returns_payload: true` | Fetch | Validate `{id}` in store (404 if unknown), return session/global payload |
| *(neither)* | Static | Return configured status, headers, and body verbatim. If the path has `{id}`, an id that no submit created returns `404` |

#### Pending responses (status and fetch steps)

Real async APIs answer "not ready yet" a few times before the result. Add `pending:` to the
`response` of a status or fetch step:

```yaml
      - step: 2
        method: GET
        path: /staylink/reports/{id}/status
        response:
          status: 200
          body: {state: DONE}
          pending:
            times: 2                 # required: the first 2 calls for each id are "pending"
            status: 202              # optional, default 202
            body: {state: RUNNING}   # optional (no body if omitted)
            headers: {Retry-After: 1}  # optional
```

- Counted per request id, so every new submit starts from zero (in memory, reset on restart).
- Needs `{id}` in the path and is not allowed on the submit step (`generates_id: true`).

#### ID delivery (submit step)

**Header delivery** — UUID returned in a response header:

```yaml
response:
  status: 202
  generates_id: true
  id_header: Location
  id_header_value: /partner/resources/{id}
```

`{id}` in `id_header_value` is replaced with the generated UUID at request time, and the other path
parameters with the ones of the request (`/hotels/{hotelId}/jobs/{id}`).

Several operations can start jobs that share one status route. Give each its own step with `generates_id: true`,
in the same datapoint; they share its payload:

```yaml
endpoints:
  - step: 1
    method: POST
    path: /partner/hotels/{hotelId}/notes-update
    response: {status: 202, generates_id: true, id_header: Location, id_header_value: "/partner/hotels/{hotelId}/updates/{id}"}
  - step: 2
    method: POST
    path: /partner/hotels/{hotelId}/rates-update
    response: {status: 202, generates_id: true, id_header: Location, id_header_value: "/partner/hotels/{hotelId}/updates/{id}"}
  - step: 3
    method: GET
    path: /partner/hotels/{hotelId}/updates/{id}
    response: {status: 200, returns_payload: true}
```

**Body delivery** — UUID returned as a JSON field in the response body:

```yaml
response:
  status: 200
  generates_id: true
  id_body_field: JobReferenceID
```

One of `id_header` or `id_body_field` is required when `generates_id: true`.

#### Path parameter

Use `{id}` as the dynamic segment in paths for steps that reference the generated UUID.
The same `{id}` token appears in the submit step's `id_header_value` and in subsequent step paths.

---

#### StayLink-style example (header delivery, 3 steps)

```yaml
- name: reservation
  description: Polling-based reservation flow
  pattern: polling
  endpoints:
    - step: 1
      method: POST
      path: /staylink/reservations
      response:
        status: 202
        generates_id: true
        id_header: Location
        id_header_value: /staylink/reservations/{id}

    - step: 2
      method: HEAD
      path: /staylink/reservations/{id}
      response:
        status: 201
        headers:
          Status: COMPLETED

    - step: 3
      method: GET
      path: /staylink/reservations/{id}
      response:
        status: 200
        returns_payload: true
```

#### BookingCo-style example (body delivery, 3 steps)

```yaml
- name: rate-push
  description: Polling-based rate push to BookingCo
  pattern: polling
  endpoints:
    - step: 1
      method: POST
      path: /bookingco/rates
      response:
        status: 200
        generates_id: true
        id_body_field: JobReferenceID

    - step: 2
      method: GET
      path: /bookingco/jobs/{id}/status
      response:
        status: 200
        body:
          status: COMPLETED

    - step: 3
      method: GET
      path: /bookingco/jobs/{id}/results
      response:
        status: 200
        returns_payload: true
```

#### 2-step example (no status check)

```yaml
- name: booking
  pattern: polling
  endpoints:
    - step: 1
      method: POST
      path: /partner/bookings
      response:
        status: 202
        generates_id: true
        id_header: Location
        id_header_value: /partner/bookings/{id}

    - step: 2
      method: GET
      path: /partner/bookings/{id}
      response:
        status: 200
        returns_payload: true
```

**Session behaviour on fetch step:**
- The id remembers the session of its submit: submitted with `X-Imnot-Session: {session_id}` → returns
  that session's payload; submitted without the header → returns the global payload. The header of
  the fetch request itself is not used
- If the matching payload is not found → returns `404`
- If the path `{id}` was not registered by a prior submit of this same datapoint → returns `404`

---

### Pattern: `callback`

**Use when:** the partner API calls back your webhook endpoint with a result instead of
waiting for you to poll. You submit a request, the partner returns immediately, and later
POSTs the result to a URL you provided.

**How it works:** imnot receives the submit request, extracts the callback URL (from a
body field or header), stores the request, returns the configured status code with a
`request_id`, then fires an outbound HTTP call to the callback URL with the stored payload.

**Required endpoints:** exactly one endpoint (the submit), or none with a [`webhook:`](#a-webhook-with-no-submit) block.

**Response config fields:**

| Field | Required | Default | Description |
|-------|----------|---------|-------------|
| `status` | No | `202` | HTTP status code returned to the submitter |
| `body`, `headers` | No | `{"request_id": …}` | What the submit answers, with [templating](#response-templating). `body: ""` answers with nothing in it |
| `callback_url_field` | One of these two | — | Body field of the submit request that contains the callback URL. It can be a path, also into XML: `Envelope.Header.ReplyTo.Address` |
| `callback_url_header` | One of these two | — | Request header that contains the callback URL |
| `callback_method` | No | `POST` | HTTP method used for the outbound callback |
| `callback_delay_seconds` | No | `0` | Seconds to wait before firing the callback |
| `callback_headers` | No | — | Extra headers on the callback request, e.g. `{X-Source: imnot}`. Values support [templating](#response-templating) (`{{request_id}}`) |
| `callback_signature` | No | — | `{secret, …}`: sign the exact JSON body sent, like Stripe, Slack, GitHub… or in your own format. See [Signatures](#signatures). With only a `secret`: `<algorithm>=<hex>` in `X-Imnot-Signature`, HMAC-SHA256 |
| `callback_retries` | No | 1 attempt | `{attempts: 1–10, backoff_seconds: 0–60}`: retry on a non-2xx answer or a network error, waiting `backoff_seconds × attempt` between tries |

Exactly one of `callback_url_field` or `callback_url_header` must be present — specifying
both or neither is a validation error caught at startup.

**Where a callback may go:** only `http`/`https`, and never a link-local or cloud metadata
address (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254`); the submit gets a `422` saying why.
Local and private addresses are fine. A server started with `IMNOT_CALLBACK_ALLOWED_HOSTS`
only calls back the hosts it lists ([cli.md](../docs/cli.md#environment-variables)).

**Example — callback URL in request body:**

```yaml
- name: rate-push
  description: Partner confirms rate update via webhook
  pattern: callback
  endpoints:
    - method: POST
      path: /partner/rates
      response:
        status: 202
        callback_url_field: callbackUrl
        callback_method: POST
        callback_delay_seconds: 0
```

Submit request your consumer sends:
```json
{ "callbackUrl": "http://your-service/webhook", "rates": [...] }
```

imnot returns:
```json
{ "request_id": "<uuid>" }
```

Then fires `POST http://your-service/webhook` with the stored payload.

**Example — callback URL in request header:**

```yaml
- name: rate-push
  description: Partner confirms rate update via webhook
  pattern: callback
  endpoints:
    - method: POST
      path: /partner/rates
      response:
        status: 202
        callback_url_header: X-Callback-URL
```

**Retrigger admin endpoint:**

For every `callback` datapoint, imnot registers an additional admin route:

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/imnot/admin/{partner}/{datapoint}/callback/{request_id}/retrigger` | Re-fire the callback for a prior submit |

Use this when the callback failed or you need to test how your service handles a repeated
delivery, without restarting the whole flow. The retrigger always uses the **current**
stored payload, so you can update the payload between attempts.

```bash
curl -X POST http://localhost:8000/imnot/admin/partner/rate-push/callback/<request_id>/retrigger
```

**Session behaviour:**
- `X-Imnot-Session` on the submit request → session payload used for the callback
- No session header → global payload used
- No payload found → callback is skipped (warning logged); submit still returns the configured status
- The retrigger uses the `session_id` from the original submit — no need to re-specify it

#### Signatures

`callback_signature` (and `webhook.signature`) needs a `secret` and, usually, a `scheme`, so the code that
verifies the real provider's webhooks accepts imnot's:

| `scheme` | Headers sent |
|----------|--------------|
| `github` | `X-Hub-Signature-256: sha256=<hex>` |
| `shopify` | `X-Shopify-Hmac-Sha256: <base64>` |
| `slack` | `X-Slack-Signature: v0=<hex>`, `X-Slack-Request-Timestamp` |
| `standard-webhooks` ([spec](https://www.standardwebhooks.com), used by Svix) | `webhook-signature: v1,<base64>`, `webhook-id`, `webhook-timestamp`. The secret is base64, with or without `whsec_` |
| `stripe` | `Stripe-Signature: t=<timestamp>,v1=<hex>` |

For any other provider, set the fields yourself; they also override the scheme's:

| Field | Default | Description |
|-------|---------|-------------|
| `header` | `X-Imnot-Signature` | Header that carries the signature |
| `algorithm` | `sha256` | Also `sha512`, `sha1` |
| `signed` | `"{body}"` | What is signed. `{body}`, `{timestamp}` (Unix seconds) and `{id}` are replaced |
| `format` | `"{algorithm}={signature}"` | The header's value. `{signature}`, `{algorithm}`, `{timestamp}` and `{id}` are replaced |
| `encoding` | `hex` | Of the signature: `hex` or `base64` |
| `secret_encoding` | `text` | `base64` if the key is the decoded secret |
| `timestamp_header`, `id_header` | — | Also send the timestamp or the event id in this header |

```yaml
callback_signature:
  secret: test-secret
  header: X-Pms-Signature
  signed: "{timestamp}.{body}"
  format: "ts={timestamp};sig={signature}"
```

`{id}` is the `request_id`: the same on every retry. Each attempt is signed again with the current time.

#### A webhook with no submit

Many webhooks answer no request: a new reservation, a cancellation. Leave `endpoints` out and add a
`webhook:` block. All its fields are optional:

| Field | Default | Description |
|-------|---------|-------------|
| `url` | — | Where to send it, when the call does not say |
| `method` | `POST` | HTTP method |
| `headers` | — | Extra headers; `{{request_id}}` is available |
| `signature` | — | See [Signatures](#signatures) |
| `retries` | 1 attempt | Same as `callback_retries` |

```yaml
- name: reservation-created
  pattern: callback
  webhook:
    headers: {X-Event: reservation.created}
    signature: {scheme: standard-webhooks, secret: whsec_dGVzdC1zZWNyZXQ=}
    retries: {attempts: 3, backoff_seconds: 1}
```

Send it with `POST /imnot/admin/{partner}/{datapoint}/callback/fire`. The body is optional JSON: `url`,
`payload` (default: the uploaded one, or the session's with `X-Imnot-Session`) and `request_id` (default: a
new one; repeat one to deliver the same event twice). It answers when the delivery ends, retries included:

```json
{"status": "delivered", "request_id": "5c0e…", "url": "http://…", "attempts": [{"status": 500}, {"status": 200}]}
```

`status` is `delivered`, `failed` (every attempt) or `refused` (an address imnot does not call). The same
route works for a `callback` with a submit endpoint, using that endpoint's `callback_*` settings.

---

### Pattern: `paginated`

**Use when:** the endpoint returns a list of items that consumers page through. Supports
`offset/limit`, `cursor`, `page-number`, and `page-number-URL` (DRF-style `next`/`previous`
links) styles.

**How it works:** you upload an array payload (the full dataset) via the admin API; imnot
slices it at request time and wraps the slice in an envelope whose field names you define in
the `pagination:` block. Supports session isolation via `X-Imnot-Session` — two test sessions
can hold independent datasets.

**Required endpoints:** at least one endpoint (typically a `GET`).

**Required YAML block:** `pagination:` must be present alongside `endpoints:`.

**Pagination config fields:**

| Field | Required | Style | Description |
|-------|----------|-------|-------------|
| `style` | Yes | all | Must be `offset_limit`, `cursor`, `page_number`, or `page_number_url` |
| `items_field` | Yes | all | Top-level response key that holds the item array (e.g. `items`, `results`, `data`) |
| `total_field` | No | all | Top-level response key for total dataset count |
| `has_more_field` | No | all | Top-level response key for boolean "more pages exist" flag |
| `next_offset_field` | No | `offset_limit` | Top-level response key for the next page's offset value (null when no more pages); silently ignored for `page_number` |
| `cursor_field` | Yes (cursor only) | `cursor` | Response key that carries the next-page cursor token (e.g. `nextCursor`); always present, `null` on last page |
| `cursor_ttl_seconds` | No | `cursor` | Seconds before a cursor expires (default 3600); `0` means never expires |
| `page_param` | No | `page_number`, `page_number_url` | Query parameter name for the page number (default `"page"`) |
| `size_param` | No | `page_number`, `page_number_url` | Query parameter name for the page size (default `"size"`) |
| `next_url_field` | Yes (`page_number_url` only) | `page_number_url` | Top-level response key for the absolute URL to the next page (null on last page) |
| `previous_url_field` | Yes (`page_number_url` only) | `page_number_url` | Top-level response key for the absolute URL to the previous page (null on first page) |
| `total_pages` | No | `page_number_url` | Report a fixed total page count independent of the uploaded array length; `has_more`/`next` become `page < total_pages` instead of being derived from array length. Recognized (inert) on other styles. |

**Query parameters — `offset_limit` style:**

| Param | Default | Behavior |
|-------|---------|----------|
| `offset` | `0` | Start position (0-based). Negative values treated as 0 |
| `limit` | `default_limit` (50) | Page size. Values ≤ 0 fall back to `default_limit` |

**Query parameters — `cursor` style:**

| Param | Default | Behavior |
|-------|---------|----------|
| `cursor` | (absent = first page) | Opaque cursor token returned by the previous response |
| `limit` | `default_limit` (50) | Page size |

**Query parameters — `page_number` style:**

| Param | Default | Behavior |
|-------|---------|----------|
| `page` (or `page_param` value) | `1` | 1-indexed page number. Values < 1 clamped to 1 |
| `size` (or `size_param` value) | `default_limit` (50) | Page size |

`default_limit` is configurable via `imnot.toml` `[pagination] default_limit`.

**Out-of-bounds:** if the requested page or offset is past the end of the dataset, the
response returns an empty array and `hasMore: false` — no error.

**Payload validation:** the uploaded payload must be a JSON **array**. If it is not, the
handler returns `422` with `"Payload must be a JSON array for the paginated pattern"`.

**Example — `offset_limit`:**

```yaml
- name: listing
  description: Paginated property listings (offset/limit)
  pattern: paginated
  endpoints:
    - method: GET
      path: /ratesync/listings
      response:
        status: 200
  pagination:
    style: offset_limit
    items_field: results
    total_field: total
    has_more_field: hasMore
    next_offset_field: nextOffset
```

Upload the dataset:
```bash
curl -X POST http://localhost:8000/imnot/admin/ratesync/listing/payload \
  -H "Content-Type: application/json" \
  -d '[{"id":1,"name":"Apt A"},{"id":2,"name":"Apt B"},{"id":3,"name":"Apt C"}]'
```

Request the first page:
```bash
curl "http://localhost:8000/ratesync/listings?offset=0&limit=2"
```

Response:
```json
{
  "results": [{"id":1,"name":"Apt A"},{"id":2,"name":"Apt B"}],
  "total": 3,
  "hasMore": true,
  "nextOffset": 2
}
```

**Example — `cursor`:**

```yaml
- name: listing
  description: Paginated property listings (cursor)
  pattern: paginated
  endpoints:
    - method: GET
      path: /ratesync/listings
      response:
        status: 200
  pagination:
    style: cursor
    items_field: results
    cursor_field: nextCursor
    cursor_ttl_seconds: 1800
    has_more_field: hasMore
```

Upload the dataset:
```bash
curl -X POST http://localhost:8000/imnot/admin/ratesync/listing/payload \
  -H "Content-Type: application/json" \
  -d '[{"id":1,"name":"Apt A"},{"id":2,"name":"Apt B"},{"id":3,"name":"Apt C"}]'
```

First request (no cursor):
```bash
curl "http://localhost:8000/ratesync/listings?limit=2"
```

Response:
```json
{
  "results": [{"id": 1, "name": "Apt A"}, {"id": 2, "name": "Apt B"}],
  "nextCursor": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "hasMore": true
}
```

Next page (pass the cursor from the previous response):
```bash
curl "http://localhost:8000/ratesync/listings?limit=2&cursor=a1b2c3d4-e5f6-7890-abcd-ef1234567890"
```

Response:
```json
{
  "results": [{"id": 3, "name": "Apt C"}],
  "nextCursor": null,
  "hasMore": false
}
```

**Example — `page_number`:**

```yaml
- name: listing
  description: Paginated property listings (page number)
  pattern: paginated
  endpoints:
    - method: GET
      path: /ratesync/listings
      response:
        status: 200
  pagination:
    style: page_number
    items_field: results
    page_param: pageNum
    size_param: perPage
    total_field: total
    has_more_field: hasMore
```

Upload the dataset:
```bash
curl -X POST http://localhost:8000/imnot/admin/ratesync/listing/payload \
  -H "Content-Type: application/json" \
  -d '[{"id":1,"name":"Apt A"},{"id":2,"name":"Apt B"},{"id":3,"name":"Apt C"}]'
```

First page:
```bash
curl "http://localhost:8000/ratesync/listings?pageNum=1&perPage=2"
```

Response:
```json
{
  "results": [{"id": 1, "name": "Apt A"}, {"id": 2, "name": "Apt B"}],
  "total": 3,
  "hasMore": true
}
```

Second page:
```bash
curl "http://localhost:8000/ratesync/listings?pageNum=2&perPage=2"
```

Response:
```json
{
  "results": [{"id": 3, "name": "Apt C"}],
  "total": 3,
  "hasMore": false
}
```

**Example — `page_number_url`:**

Reproduces Django REST Framework's `PageNumberPagination` envelope: absolute `next`/`previous`
URL strings instead of an opaque cursor or a `hasMore` boolean. URLs are built from
`app.state.base_url` (not the incoming request's `Host` header), so they stay externally
reachable even when imnot runs behind Docker or EKS.

```yaml
- name: listing
  description: Paginated property listings (DRF-style page-number URLs)
  pattern: paginated
  endpoints:
    - method: GET
      path: /ratesync/listings
      response:
        status: 200
  pagination:
    style: page_number_url
    items_field: results
    total_field: count
    next_url_field: next
    previous_url_field: previous
```

Upload the dataset:
```bash
curl -X POST http://localhost:8000/imnot/admin/ratesync/listing/payload \
  -H "Content-Type: application/json" \
  -d '[{"id":1,"name":"Apt A"},{"id":2,"name":"Apt B"},{"id":3,"name":"Apt C"}]'
```

First page:
```bash
curl "http://localhost:8000/ratesync/listings?page=1&size=2"
```

Response:
```json
{
  "count": 3,
  "next": "http://localhost:8000/ratesync/listings?page=2&size=2",
  "previous": null,
  "results": [{"id": 1, "name": "Apt A"}, {"id": 2, "name": "Apt B"}]
}
```

Follow the `next` URL:
```bash
curl "http://localhost:8000/ratesync/listings?page=2&size=2"
```

Response (last page — `next` is now `null`, `previous` points back at page 1):
```json
{
  "count": 3,
  "next": null,
  "previous": "http://localhost:8000/ratesync/listings?page=1&size=2",
  "results": [{"id": 3, "name": "Apt C"}]
}
```

**Fixed page count independent of uploaded data (`total_pages`):**

```yaml
  pagination:
    style: page_number_url
    items_field: results
    next_url_field: next
    previous_url_field: previous
    total_pages: 5
```

With `total_pages: 5`, every request (page 1 through page 5) returns the full uploaded array as
`results`, and `next` stays populated through page 4, becoming `null` only at `page=5` —
regardless of how many items were actually uploaded. Useful for testing "does my consumer stop
after N pages" without uploading N pages of realistic data. Requests for `page=6` and beyond are
tolerated the same as any other out-of-range page (full array still returned, `next: null`, no
error).

---

## Request validation

Any endpoint can declare a `validate:` block. imnot checks the request at the configured endpoint before returning the mock response; any violation produces a `422` with a list of error strings — no mock response is returned.

Validation is **opt-in**: absence of `validate:` means no validation is applied.

### Structure

```yaml
validate:
  body:                     # checks JSON request body fields (parsed as dict)
    <field-name>:
      required: true        # missing field → error
      type: string          # type mismatch → error
      allowed: [a, b, c]   # value not in list → error
      pattern: '^[A-Z]+'   # string not matching regex → error
      min: 1               # numeric value below min → error
      max: 100             # numeric value above max → error
  query:                    # checks URL query parameters (always strings; coerced for type checks)
    <param-name>:
      <same rule attributes as body>
  headers:                  # checks request headers (always strings; coerced for type checks)
    <header-name>:
      <same rule attributes as body>
```

### Rule attributes

| Attribute | Applies to | Description |
|-----------|-----------|-------------|
| `required` | body / query / headers | `true` → missing field is an error. Default: `false` |
| `type` | body / query / headers | Expected type: `string`, `integer`, `number`, `boolean`, `array`, `object`. Query and header values (always strings) are coerced before the type check |
| `allowed` | body / query / headers | List of permitted values. Value not in the list → error |
| `pattern` | string fields | Python-style regex. Applied only when value is a string; non-strings produce a type error first |
| `min` | numeric fields | Minimum value (inclusive) |
| `max` | numeric fields | Maximum value (inclusive) |

All violations are collected before returning — the `detail` list contains every error found, not just the first one.

### 422 response shape

```json
{
  "detail": [
    "body.reservation_id: required",
    "body.nights: must be at least 1",
    "headers.X-Partner-ID: does not match pattern '^P-[0-9]+'"
  ]
}
```

Error message format: `"<section>.<field>: <reason>"` where `section` is `body`, `query`, or `headers`.

### Example

```yaml
- name: reservation
  pattern: fetch
  endpoints:
    - method: POST
      path: /partner/reservations
      validate:
        body:
          reservation_id:
            required: true
            type: string
          nights:
            required: true
            type: integer
            min: 1
            max: 365
          status:
            type: string
            allowed: [pending, confirmed, cancelled]
        query:
          currency:
            type: string
            allowed: [USD, EUR, GBP]
        headers:
          X-Partner-ID:
            required: true
            pattern: '^P-[0-9]+'
      response:
        status: 200
```

### Notes

- `validate:` is per-endpoint, not per-datapoint. Different endpoints within a polling datapoint (submit POST vs. fetch GET) can have independent rule sets.
- `static` endpoints support `validate:`. If validation rules change, a server restart is required — `POST /imnot/admin/reload` updates the response body only.
- Unknown top-level keys under `validate:` (anything other than `body`, `query`, `headers`) raise a `ValueError` at startup.
- Unknown rule attributes under a field raise a `ValueError` at startup.

---

## Response templating

String values in a `static` body, a polling static step's body, and a callback payload can use
data from the request:

| Placeholder | Value |
|-------------|-------|
| `{{path.id}}` | A path parameter (any name: `{{path.property_id}}`) |
| `{{query.lang}}` | A query parameter |
| `{{headers.X-Trace-Id}}` | A request header (case-insensitive) |
| `{{body.order.id}}` | A field of the JSON or [XML](#xml-and-other-text) request body; dots go into objects, numbers into lists (`{{body.items.0.sku}}`) |
| `{{request_id}}` | Callback only: the `request_id` returned to the submitter, so the callback can be correlated |

```yaml
response:
  status: 200
  body:
    bookingId: "{{path.id}}"
    nights: "{{body.nights}}"          # whole-string placeholder keeps the JSON type: 2, not "2"
    message: "Confirmed {{path.id}}"   # inside a longer string the value is inserted as text
```

- A missing value renders as `""` (or `null` when the placeholder is the whole string).
- Only these roots are recognized; other `{{…}}` text is left as is.
- For callbacks the context is the submit request. A retrigger (`POST …/callback/{request_id}/retrigger`)
  only knows `{{request_id}}`; other placeholders render as `""` / `null` (see above).

---

## One URL for several messages (`match:`)

Some APIs have a single URL, and the message says what to do: SOAP, HTNG, JSON-RPC. Write one datapoint per message,
all with the same path, and tell each which requests it answers:

```yaml
- name: create-reservation
  pattern: static
  endpoints:
    - method: POST
      path: /kestrelpms/soap
      match: body.Envelope.Body.CreateReservationRequest
      response: {status: 200, body: <Created/>}

- name: get-reservation
  pattern: fetch                        # any pattern
  endpoints:
    - method: POST
      path: /kestrelpms/soap
      match: body.Envelope.Body.GetReservationRequest
      response: {status: 200}
```

| `match:` | It answers when… |
|---|---|
| `body.Envelope.Body.CreateReservationRequest` | That is in the request |
| `[body.order, headers.X-Version]` | All of them are |
| `{headers.SOAPAction: "urn:create"}` | It has that value. Quotes around the value in the request do not matter |
| `{body.type: [created, updated]}` | It has one of those values |

- Look in `body.`, `headers.`, `query.` or `path.`, with the names of [templating](#response-templating) and, for XML,
  of [XML requests](#xml-and-other-text).
- The first one in the file that matches answers. One with no `match:` answers the rest, wherever it is in the file.
  Without one, a message nobody matches gets a `404` that lists what would.
- Each keeps its own payload, failures and rate limit, and the request journal says which one answered.
- The endpoints that share a path must be of the same partner.

**Asynchronous SOAP (WS-Addressing, HTNG).** The request says in `ReplyTo` where to send the answer, and the answer
repeats its `MessageID` in `RelatesTo`. That is a `callback`:

```yaml
- name: update-rates
  pattern: callback
  endpoints:
    - method: POST
      path: /kestrelpms/soap
      match: body.Envelope.Body.UpdateRatesRequest
      response:
        status: 202
        body: ""                                             # an empty acknowledgement
        callback_url_field: Envelope.Header.ReplyTo.Address
        callback_headers: {Content-Type: text/xml; charset=utf-8}
```

Its payload is the answer, with `<wsa:RelatesTo>{{body.Envelope.Header.MessageID}}</wsa:RelatesTo>` in it. A `ReplyTo`
that says `anonymous` asks for the answer in the same response, so this gets a `422`: use `fetch` or `static` for those.
A complete example is in [the recipe](../docs/recipes/test_soap_single_url.py).

---

## XML and other text

Text that starts with `<` is XML. imnot sends it exactly as written, as `application/xml`, wherever a JSON payload or
`body:` can go: every answer except `paginated`, webhooks, `pending:`, `fail:` and `error:`.

```yaml
- name: availability
  pattern: static
  endpoints:
    - method: POST
      path: /alderxml/availability
      response:
        status: 200
        headers: {Content-Type: text/xml}      # optional
        body: |
          <AvailabilityResponse EchoToken="{{body.AvailabilityRequest.@EchoToken}}">
            <Room Type="DBL" Available="3"/>
          </AvailabilityResponse>
```

Upload one like any payload (`--data-binary` keeps the line breaks), or save it as `payloads/<datapoint>.xml`:

```bash
curl -X POST http://localhost:8000/imnot/admin/alderxml/reservation/payload --data-binary @reservation.xml
```

From Python, `set_payload("alderxml", "reservation", "<Reservation/>")`. With `payload_by`, the payload is still a JSON
object, with the XML of each id as a string.

**XML requests** can be used in `validate:`, `{{body.x}}` and `rate_limit.by`. The first name is the root element,
attributes start with `@`, and namespace prefixes are left out:

| In the request | Name |
|---|---|
| `<soap:Envelope><soap:Body><Search>…` | `body.Envelope.Body.Search` |
| `<Search EchoToken="7">` | `body.Search.@EchoToken` |
| The second `<Room>` of `<Search>` | `body.Search.Room.1` |
| The text of `<Guest Id="3">Ana</Guest>`, with or without attributes | `body.Search.Guest` |

- Values put into XML by a placeholder or an [entity](#generated-data-entities) are escaped (`&` → `&amp;`).
- The answer goes out in the encoding that the document declares, UTF-8 without one.
- imnot does not check that your XML is well formed, so you can also test a broken answer.
- A request with a DTD (`<!DOCTYPE …>`) is not read: its fields count as missing.
- `validate:` checks the first level, which in XML is the root element.
- The polling submit step gives its id in a header, or in JSON.
- Other text, such as CSV, needs its type: `headers: {Content-Type: text/csv}`. Without one it is a JSON string.

---

## Failures and latency

Any endpoint, in any pattern, can simulate a slow or failing partner so you can test timeouts,
retries and dead-letter handling:

```yaml
endpoints:
  - method: GET
    path: /bookingco/v1/charges
    delay_ms: 1500                  # every response waits 1.5 s (0–60000)
    fail:
      status: 503                   # required
      first_n: 2                    # fail the first 2 calls, then respond normally (omit: always fail)
      headers: {Retry-After: 1}     # optional
      body: {error: "unavailable"}  # optional, default {"detail": "Simulated failure (imnot fail: block)"}
    response:
      status: 200
```

- Order: `rate_limit:` first, then the delay, then the failure, then the normal handler (`validate:`
  included). A failing endpoint fails before validating, like a partner that is down.
- `first_n` is counted per session (`X-Imnot-Session`), or globally without one, so parallel tests
  don't share a counter. `DELETE /imnot/admin/faults` resets every counter; a restart does too.
- A timeout is just a `delay_ms` longer than your client's timeout.
- Like `validate:` and `rate_limit:`, changes need a restart (not picked up by `POST /imnot/admin/reload`).

---

### Partner-shaped errors (`error:`)

By default a failed `validate:` answers `422 {"detail": [...]}` and an exceeded `rate_limit:`
answers `429 {"detail": "Rate limit exceeded: …"}` with `Retry-After`. To answer like the real
partner instead, add an `error:` block inside `validate:` or `rate_limit:`:

```yaml
validate:
  query:
    id: {required: true}
  error:
    status: 400
    headers: {X-Error-Code: INVALID}
    body: {code: INVALID_REQUEST, message: "{{message}}", details: "{{errors}}"}
rate_limit:
  requests_per_minute: 60
  error:
    status: 429
    body: {error: too_many_requests, retryInSeconds: "{{retry_after}}"}
```

| Placeholder | In | Value |
|-------------|----|-------|
| `{{errors}}` | `validate.error` | The list of validation errors (a whole-string placeholder becomes the JSON list) |
| `{{message}}` | `validate.error` | The errors joined with `; ` |
| `{{retry_after}}` | `rate_limit.error` | Seconds until the next request is allowed (`Retry-After` is always sent too) |
| `{{limit}}` | `rate_limit.error` | `requests_per_minute` |

`status` is required; `body` and `headers` are optional (no `body` → an empty response). A
placeholder from the other block renders empty; a list in a header is joined with `; `.

---

## Rate limiting

Two uses, with the same rules:

- **Make the mock limit you**, like the partner does, to test how your code reacts to a `429`.
- **Check that your code respects a limit.** With `enforce: false` nothing is rejected: imnot only counts, and
  [reports](#did-my-code-stay-within-the-limit) the peak and every request that went over.

Rules go on one endpoint (`rate_limit:`, a rule or a list) or on the whole partner (`rate_limits:`, a list whose
count is shared by all its endpoints). All the rules that apply to a request must let it through:

```yaml
partner: harbourpms
rate_limits:
  - {name: per-second, limit: 10, per: 1s, by: credential}
  - {name: daily, limit: 5000, per: 1d, algorithm: fixed_window, by: headers.X-Hotel-Id}
datapoints:
  - name: rates
    pattern: fetch
    endpoints:
      - method: GET
        path: /harbourpms/rates
        rate_limit: {limit: 60, per: 1m}       # also this one, for this endpoint alone
        response: {status: 200}
```

`rate_limit: {requests_per_minute: 60}` is short for a token bucket of 60 per minute.

| Field | Default | Description |
|-------|---------|-------------|
| `limit` | required | How many |
| `per` | required, except for `concurrency` | `500ms`, `10s`, `1m`, `1h`, `1d`, or a number of seconds |
| `algorithm` | `sliding_window` | See below |
| `burst` | `limit` (token), `0` (leaky) | `token_bucket`: how many can go at once. `leaky_bucket`: how many can wait (at most 60 s) |
| `window` | `clock` | `fixed_window`: starts on the clock (`1m` at :00, `1d` at midnight UTC) or at the `first_request` |
| `by` | everyone together | One or several of `credential`, `ip`, `endpoint`, `headers.<name>`, `query.<name>`, `path.<name>`, `body.<field>`: each value has its own count |
| `unit` | `requests` | `cost`: each request counts its endpoint's `rate_limit_cost` instead of 1 |
| `count_rejected` | `false` | Rejected requests count too, so retrying without waiting keeps you out |
| `block_for` | — | Going over the limit blocks everything for this long, e.g. `5m` |
| `enforce` | `true` | `false`: count and report, never reject |
| `headers` | — | Quota headers on every answer, see below |
| `retry_after` | `seconds` | Format of `Retry-After`: `seconds`, `http-date` or `none` |
| `error` | `429` | The rejection's status, body and headers ([`error:`](#partner-shaped-errors-error)) |
| `name` | from the rule | Identifies it in the report and in `{{rule}}` |
| `only` | all | `rate_limits:` only: the endpoints it applies to, e.g. `["GET /harbourpms/rates"]` |

**Algorithms.** Pick the one in the partner's documentation. If it only says "100 per minute", `sliding_window`
is the safest reading: code that stays within it also stays within a `fixed_window`, or a `token_bucket` with the
default `burst`, of the same numbers. The other three can reject requests it allows.

| `algorithm` | Behaviour |
|-------------|-----------|
| `sliding_window` | Never more than `limit` in any `per` |
| `sliding_counter` | The approximation many gateways use: the previous window counts in proportion to how much it overlaps |
| `fixed_window` | A counter that restarts every `per`; two bursts can meet at the boundary |
| `token_bucket` | Allows a burst, then refills at `limit`/`per` |
| `leaky_bucket` | Answers at `limit`/`per`: up to `burst` requests are held until their turn, the rest are rejected |
| `concurrency` | At most `limit` requests in progress. Combine it with `delay_ms`, or answers are too fast to overlap |

**Requests that weigh more.** `rate_limit_cost:` on an endpoint is a number, or where to read it in the request
(`query.limit`, `body.count`…). It counts in the rules with `unit: cost`.

**Quota headers.** `headers:` takes a style, or a mapping of your own:

| `headers` | Sends |
|-----------|-------|
| `x-ratelimit` | `X-RateLimit-Limit`, `-Remaining`, `-Reset` (Unix time) |
| `x-ratelimit-seconds` | The same, with `-Reset` in seconds from now |
| `ratelimit` | `RateLimit-Limit`, `-Remaining`, `-Reset` (seconds) |
| `ratelimit-structured` | `RateLimit-Policy: "name";q=60;w=60` and `RateLimit: "name";r=59;t=60`, listing every rule |

With several rules, the first three describe the one that rejected or the closest to its limit. In your own
headers and in `error:` you can use `{{limit}}`, `{{remaining}}`, `{{used}}`, `{{reset}}` (Unix time),
`{{reset_after}}` and `{{retry_after}}` (seconds), `{{reset_iso}}`, `{{window}}` (seconds) and `{{rule}}`.

### Did my code stay within the limit?

`GET /imnot/admin/rate-limits` (`?partner=`, `?session=`) has one entry per rule, session and `by` value:

```json
{
  "partner": "harbourpms", "scope": "partner", "rule": "per-second", "algorithm": "sliding_window",
  "limit": 10, "description": "10 requests per second", "enforced": false, "session_id": null, "by": {},
  "status": "exceeded", "requests": 340, "peak": 14, "peak_at": "2026-12-27T10:00:03.120+00:00",
  "exceeded": 6, "early_retries": 0,
  "exceeded_by": [{"at": "2026-12-27T10:00:03.018+00:00", "request": "GET /harbourpms/rates", "used": 11}]
}
```

- `exceeded` counts the requests over the limit, `exceeded_by` lists the first 10, and `peak` is the most that was
  in use at once, including a request that was rejected.
- `early_retries`: requests that came before the last `Retry-After` was over.
- The count does not come from the request journal, so its 1000-entry cap does not matter in a long run.
- Credentials show up as a fingerprint, never as they were sent.

`DELETE /imnot/admin/rate-limits` starts again. In pytest: `imnot_session.assert_within_rate_limits()`.

### Good to know

- **Each session has its own count**, so tests do not use up each other's quota. Requests without a session
  share one, like the clients of one account.
- Limits are checked before `fail:`, `delay_ms`, `validate:` and the payload.
- State is in memory: a restart, or replacing the partner over HTTP, starts it again. Changed rules on a route that
  stays need a restart (or `POST /imnot/admin/partners?force=true`), like `validate:`.
- Not covered: limits by bandwidth, by calendar month, or that change with the partner's load.

---

## Generated data (`entities:`)

Invented data that agrees with itself: one call makes up a reservation and puts it in every payload that mentions
it, so the webhook, the detail and the list all have the same id and dates. It works for anything: rates, guests,
availability.

```yaml
partner: harbourpms
datapoints: [...]          # reservation-created (callback), reservation (fetch), reservations (paginated)

entities:
  reservation:
    values:                                    # generated from top to bottom
      id: "R-{{digits(8)}}"
      guest: "{{first_name}} {{last_name}}"
      nights: "{{int(1, 7)}}"
      check_in: "{{today(+10d)}}"
      check_out: "{{date(check_in, nights)}}"  # uses the values above it
      status: CONFIRMED
    payloads:                                  # by datapoint
      reservation-created: {reservationId: "{{id}}"}
      reservation: {id: "{{id}}", guest: "{{guest}}", stay: {from: "{{check_in}}", to: "{{check_out}}"}}
      reservations: {id: "{{id}}", status: "{{status}}"}
    variants:                                  # optional: what changes in each one
      cancelled: {status: CANCELLED}
      long_stay: {nights: 30}
```

```python
booking = imnot_session.create("harbourpms", "reservation", guest="Ana Silva")   # give any value yourself
imnot_session.fire_webhook("harbourpms", "reservation-created", my_webhook_url)
assert my_service.saved_ids() == [booking["id"]]

booking.update("cancelled")                    # the same reservation, now cancelled
```

Or over HTTP, `POST /imnot/admin/partners/harbourpms/entities/reservation`, with an optional body and
`X-Imnot-Session` (without it, the payloads are the global ones):

| Body field | Description |
|------------|-------------|
| `variant` | One of the entity's `variants` |
| `values` | Values to use instead of the generated ones |
| `seed` | The same seed makes the same entity. It comes back in the answer (and in the `repr` of the Python object), to reproduce a failure. Dates made with `today` and `now` still follow the calendar |
| `count` | How many to make, up to 1000 |

The answer has `items`, each with its `seed`, `values` and `payloads`.

**Where each payload goes.** A datapoint with `payload_by` gets it under the entity's `key` (its first value, unless
you set `key: <value name>`). A `paginated` one gets it as one more item of the list, in the place of the item with
the same key if there is one. Any other datapoint keeps only the last one.

**Generators**

| Write | Get |
|-------|-----|
| `{{uuid}}` | A UUID |
| `{{digits(8)}}`, `{{letters(4)}}` | Random digits, as text, or capital letters |
| `{{int(1, 7)}}`, `{{decimal(80, 250)}}` | A number between the two; `decimal` has two decimals |
| `{{choice(LIS01, OPO02)}}` | One of them, as text |
| `{{multiply(rate, nights)}}` | The product of two values |
| `{{first_name}}`, `{{last_name}}`, `{{email}}` | An invented person. Emails are `@example.com`, which nobody receives |
| `{{today}}`, `{{today(+10d)}}` | A date (UTC) |
| `{{now}}`, `{{now(-2h)}}` | A date and time, `2027-01-31T10:00:00Z` |
| `{{date(check_in, nights)}}`, `{{date(check_in, +2w)}}` | Another date plus some days, or an offset in `m`, `h`, `d` or `w` |

Alone in a string, a placeholder keeps its type (`"{{nights}}"` → `3`). Payloads can also use the placeholders of
[response templating](#response-templating) and webhooks, such as `{{request_id}}`; those are filled in when it is sent.

---

## Payload files

For the patterns that serve a payload (`fetch`, `polling`, `callback`, `paginated`), you can keep the
payload in the repo next to the YAML instead of uploading it on every run:

```
partners/bookingco/
├── partner.yaml
└── payloads/
    ├── charges.json        ← global payload for the "charges" datapoint
    └── invoice.xml         ← the same, in XML
```

- The file name is the datapoint name. The content is exactly what you would `POST` to
  `/imnot/admin/<partner>/<datapoint>/payload` (for `paginated`, a JSON array of items).
- Files are loaded as the **global** payload at `imnot start` and on every `POST /imnot/admin/reload`.
  They overwrite a global payload uploaded earlier for the same datapoint, so the repo stays the
  source of truth. Session payloads (`X-Imnot-Session`) are never touched.
- A file that is neither JSON nor XML, a second file for the same datapoint, a name that matches no datapoint, or a non-array `paginated` payload is
  skipped with a warning in the log; `imnot validate` reports it as an error.
- Deleting a file does **not** clear the global payload it seeded (it lives in `imnot.db`). To reset
  it, upload a new one or delete `imnot.db`.

---

## Auto-generated admin endpoints

For every `fetch`, `polling`, `callback`, or `paginated` datapoint, imnot automatically registers these
admin endpoints — no extra YAML required:

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/imnot/admin/{partner}/{datapoint}/payload` | Upload global payload (last write wins) |
| `GET`  | `/imnot/admin/{partner}/{datapoint}/payload` | Inspect current global payload |
| `POST` | `/imnot/admin/{partner}/{datapoint}/payload/session` | Upload session payload → returns `session_id` |
| `GET`  | `/imnot/admin/{partner}/{datapoint}/payload/session/{session_id}` | Inspect a session payload |

`oauth` and `static` datapoints do **not** get these endpoints. Their responses are fully
defined by the YAML and never use the payload store. `paginated` follows the same admin
routes as `fetch` — upload the full array once; the handler slices at request time.

Fixed infra endpoints (always available regardless of partners loaded):

| Method | Path | Description |
|--------|------|-------------|
| `GET`  | `/imnot/admin/partners` | List all loaded partners and their datapoints |
| `POST` | `/imnot/admin/partners` | Register a new partner from a raw YAML body — routes go live immediately |
| `GET`  | `/imnot/admin/sessions` | List all active sessions |
| `POST` | `/imnot/admin/reload`   | Hot-reload partner YAMLs — updates static bodies in place, registers new routes, unregisters removed ones (a partner whose YAML fails to load keeps its routes) |

`POST /imnot/admin/partners` is the HTTP equivalent of `imnot generate` — use it when imnot
runs in a container and you cannot exec in to run the CLI. See the main README for usage examples.

---

## Checklist before saving a partner.yaml

Run `imnot validate` to check all of this automatically. Unknown keys (usually typos like `respose:`) are only a warning in the server log at `imnot start` / reload, so a partner that loads today keeps loading; `imnot validate`, `imnot generate` and `POST /imnot/admin/partners` reject them.

- [ ] `partner` value is lowercase with no spaces or special characters
- [ ] Each datapoint has a unique `name` within the file
- [ ] `pattern` is one of `oauth`, `polling`, `static`, `fetch`, `callback`, `paginated`
- [ ] If the token endpoint returns non-standard fields, use `static` not `oauth`
- [ ] Every `oauth` datapoint has exactly one `POST` endpoint
- [ ] Every `polling` datapoint has at least two endpoints, each with a unique `step` number
- [ ] The polling submit step has `generates_id: true` with either `id_header` or `id_body_field`
- [ ] If `id_header` is used, `id_header_value` contains `{id}`
- [ ] Polling steps that reference the generated UUID use `{id}` in their path
- [ ] The polling fetch step has `returns_payload: true`
- [ ] A `pending:` block has `times` (positive integer), is on a step whose path has `{id}`, and not on the submit step
- [ ] Every `callback` datapoint has exactly one endpoint with exactly one of `callback_url_field` or `callback_url_header` set (not both, not neither), or a `webhook:` block and no endpoints
- [ ] Every `paginated` datapoint has a `pagination:` block with `style` (`offset_limit`, `cursor`, `page_number`, or `page_number_url`) and `items_field` set
- [ ] If `style: cursor`, `cursor_field` is also set in the `pagination:` block
- [ ] If `style: page_number_url`, `next_url_field` and `previous_url_field` are both set in the `pagination:` block
- [ ] The `pagination:` block contains only recognized keys: `style`, `items_field`, `total_field`, `has_more_field`, `next_offset_field`, `cursor_field`, `cursor_ttl_seconds`, `page_param`, `size_param`, `next_url_field`, `previous_url_field`, `total_pages`
- [ ] The payload uploaded for a `paginated` datapoint is a JSON array (not an object)
- [ ] All `response` blocks are nested inside their endpoint, not at the datapoint level
- [ ] No two endpoints across the whole file share the same `method` + `path` combination, unless a [`match:`](#one-url-for-several-messages-match) tells them apart
- [ ] No endpoint in this file shares `method` + `path` with an endpoint in any other partner file — imnot enforces this at startup and will refuse to start if a conflict is detected
- [ ] If `validate:` is declared on an endpoint, only `body`, `query`, and `headers` are valid top-level keys — unknown keys raise an error at startup
- [ ] Field rules under `validate:` use only recognized attributes: `required`, `type`, `allowed`, `pattern`, `min`, `max` — unknown attributes raise an error at startup
- [ ] Every `entities:` payload names a datapoint that takes payloads, and uses only names in its `values`
- [ ] Every rate limit rule has `limit` and `per` (or `requests_per_minute` alone); one shared by several endpoints goes in the partner's `rate_limits:`
- [ ] Every `path` starts with `/`, every `method` is a standard HTTP verb and every `status` is an integer between 100 and 599
- [ ] After saving, call `POST /imnot/admin/reload` or restart the server to pick up changes

---

## Guidance for AI-assisted YAML generation

From a Swagger/OpenAPI document, run [`imnot import openapi`](../docs/openapi.md) first and improve its result.
When generating a `partner.yaml` from a Confluence page or API documentation, follow this process:

1. **Identify authentication** — if the API uses OAuth 2.0 client credentials and returns
   the standard `access_token / token_type / expires_in` shape, use the `oauth` pattern.
   If the token response contains **any custom fields**, use `static` with a `body:` block.

2. **Identify polling resources** — if an endpoint submits work and the result is fetched
   later (by polling a status endpoint or following a location header), map the full
   sequence to the `polling` pattern. Define as many steps as the real API uses.

3. **Identify paginated list endpoints** — if an endpoint returns a list of items with
   `offset`/`limit` query parameters, use `paginated` with `style: offset_limit`. If it uses
   cursor tokens, use `style: cursor`. If it uses a page number (e.g. `page=1`), use
   `style: page_number`. Upload the full dataset as an array; imnot handles slicing at request time.

4. **Identify sync resources** — if an endpoint simply returns the current state of a
   single resource (not a list), use the `fetch` pattern.

5. **Identify webhooks** — if the API calls you back after a request that includes the callback URL, use
   `callback` with an endpoint. If it notifies you on its own (events, subscriptions), use `callback`
   with a `webhook:` block and no endpoints. Pick the signature `scheme` the documentation describes.

6. **One datapoint per independent resource** — if the API has `/reservations` and
   `/guests` as separate resources with separate payloads, define two datapoints.

7. **Do not invent patterns** — only use patterns listed in this guide. If the API
   behaviour does not fit any listed pattern, flag it rather than forcing a fit.

8. **Use the checklist above** before finalising the output.
