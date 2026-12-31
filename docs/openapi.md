# From an OpenAPI document to a mock

If the partner publishes an OpenAPI 3 or Swagger 2 document, one command writes the mock:

```bash
imnot import openapi partner-api.yaml          # a file or a URL, JSON or YAML
imnot start
```

It creates `partners/<name>/partner.yaml` and one file per answer in `partners/<name>/payloads/`. The paths are the
real ones, base path included, so your code only changes the host. From there it is a partner like any other: edit
it, upload answers per test, add failures.

In the admin UI, use **Import OpenAPI** in the Partners tab: choose the file or paste it. To load it into a running
server from a script, `POST` it to [`/imnot/admin/partners/import/openapi`](admin-api.md). Both take one self-contained
document; only the command follows references to files next to it.

| Option | Description |
|--------|-------------|
| `--partner <name>` | Name of the partner. Default: from the document's title |
| `--only <pattern>` | Import only some operations, by path, `operationId` or tag, with `*`. Repeatable: `--only '/reservations*' --only Rates` |
| `--validate` | The mock answers `422` to requests that do not follow the document (required fields, types, allowed values…) |
| `--base-path <path>` | Path before every route, instead of the one in the document |
| `--dry-run` | Print the `partner.yaml` and write nothing |
| `--force` | Overwrite the partner, payloads included |
| `--partners-dir <path>` | Where to write. Default: `partners` |

Large APIs have hundreds of operations. Import the ones your code calls with `--only`: the YAML stays readable.

## What each operation becomes

| In the document | In imnot |
|-----------------|----------|
| The OAuth token URL, or a `POST` that answers `access_token` | [`oauth`](patterns.md) |
| An operation that answers `202`, and the `GET` with its result | `polling`, with the `HEAD` status check in between if there is one. [More below](#jobs) |
| A list with `offset`/`limit`, `cursor` or page parameters | `paginated` |
| `webhooks`, `x-webhooks` and `callbacks` | `callback`: your test sends it with [`fire_webhook`](pytest.md) |
| Any other operation with a JSON answer | `fetch`, by id when the path ends in a parameter |
| An answer without a body, such as `204` | `static` |

The answers are the examples in the document. Without examples they are made from the schema: right types and
allowed values, but not data that makes sense together. For that, add an
[`entities:`](../partners/README.md#generated-data-entities) block.

### Jobs

imnot looks for the `GET` with the result of a job in this order:

1. The `links` of the `202` answer.
2. The same path plus an id: `POST /exports` and `GET /exports/{id}`.
3. A path that ends with the same words: `POST /hotels/{hotelId}/notesMassUpdate` and `GET /hotels/{hotelId}/massUpdate/{id}`.
4. If the `202` has a `Location` header, the only `/jobs/{id}`, `/operations/{id}` or `/tasks/{id}` there is.

The last two are a guess, so the command prints a note: check them. When several operations lead to the same `GET`,
they go in one datapoint and share its payload.

## What to check afterwards

The command prints a note for whatever it left out or could not know. Usually:

- **An id answers `404`.** Only the ids in the payload exist, like in a real API. `payloads/get-reservation.json` has
  one, taken from the document's example (or `1`). Add yours there or per test.
- **Webhook signatures.** Documents do not say how webhooks are signed. Add
  [`signature:`](../partners/README.md#pattern-callback) if they are.
- **Rate limits.** Add [`rate_limits:`](../partners/README.md#rate-limiting) from the partner's documentation.
- **Paginated envelopes.** imnot sends the list, the total and the "more pages" fields. Others, such as `offset`, are
  left out.

Not supported: answers that are not JSON, and references to documents on other servers (download a bundled one). Only
the first success answer of each operation is imported; for the errors, use
[`fail:`](../partners/README.md#failures-and-latency).

## With no document: an AI assistant

When there are only web pages or a PDF, paste this into your assistant:

```
I use imnot to mock external APIs for integration testing.
Generate a partner.yaml file in imnot format for [service name].
Schema reference: https://github.com/edu2105/imnot/blob/main/partners/README.md
Endpoints, webhooks and rate limits to mock: [paste the documentation]
Add an entities: block that generates the main objects, with the same ids in every payload.
Output only the YAML — no code, no explanation.
```

Check the result with `imnot validate` before starting.
