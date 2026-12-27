# Using imnot from Node, Java or any other language

imnot is a server: your code calls it like the real API, whatever language it is in. For the tests, everything the
Python client does is a few HTTP calls. There is a small class for each language, ready to copy:

| Language | The class | Tests that use it |
|---|---|---|
| Node 20+ | [imnot.mjs](recipes/node/imnot.mjs) | [imnot.test.mjs](recipes/node/imnot.test.mjs): retries after a `503`, and a webhook |
| Java 17+ | [ImnotSession.java](recipes/java/src/test/java/ImnotSession.java) | [ImnotTest.java](recipes/java/src/test/java/ImnotTest.java): the same two, with JUnit 5 |

They run in imnot's own CI.

Java needs imnot 1.13.0 or later: before that, a `POST` from Java's own `HttpClient` lost its body. The server logs
`Unsupported upgrade request` for each of its requests, because the client offers HTTP/2 first; you can ignore it.

## 1. Start imnot

In the folder that has your `partners/`:

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD/partners:/app/partners:ro" \
  -e IMNOT_STATELESS=1 -e IMNOT_STRICT=1 ghcr.io/edu2105/imnot
```

Or, with Python on the machine, `pipx install imnot` and `imnot start --stateless --strict`. In CI, see
[ci.md](ci.md#any-language-a-docker-run-step).

## 2. Write the test

```js
import assert from "node:assert/strict";
import { test } from "node:test";
import { ImnotSession } from "./imnot.mjs";
import { guestName } from "./my-client.mjs";      // your code

test("reads the guest of a reservation", async () => {
  const imnot = new ImnotSession();
  await imnot.setPayload("staylink", "reservation", { guest: "Ana Lee" });

  assert.equal(await guestName(imnot.baseUrl), "Ana Lee");
});
```

`baseUrl` carries the session, so each test only sees its own answers and they can run in parallel. If your code
cannot use a base URL with a path, give it `url` and `apiKey` as its API key, token or client secret.

## The calls, for another language

Choose a random session id for each test: letters, digits, `.`, `_`, `:` or `-`. Send it to the admin API in the
`X-Imnot-Session` header.

| To… | Call | Body |
|---|---|---|
| Point your code at the session | Base URL `http://localhost:8000/imnot/s/<id>` | |
| Set an answer | `POST /imnot/admin/<partner>/<datapoint>/payload/session` | The answer |
| Make up an entity | `POST /imnot/admin/partners/<partner>/entities/<entity>` | `{"values": {…}, "variant": "…"}`, both optional. The result is in `items[0].values` |
| Send a webhook | `POST /imnot/admin/<partner>/<datapoint>/callback/fire` | `{"url": "http://…"}` |
| Read what your code sent | `GET /imnot/admin/requests?session=<id>` | Newest first |
| Check the rate limits | `GET /imnot/admin/rate-limits?session=<id>` | |

If the server has an admin key, add `Authorization: Bearer <key>` to all of them. More in the
[admin API reference](admin-api.md).

## Webhooks when imnot runs in Docker

Inside the container, `127.0.0.1` is the container and not your machine:

- **Linux and CI:** run it with `--network host` instead of `-p`, and `127.0.0.1` works.
- **Docker Desktop (Mac, Windows):** use `http://host.docker.internal:<port>` as the webhook URL, and make your
  service listen on `0.0.0.0`.
