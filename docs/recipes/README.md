# Recipes

One recipe per kind of third-party API: a `partner.yaml` that mocks it and a pytest test that uses
it. The tests run in imnot's own CI, so what you copy works.

| The API you depend on… | Mock | Test |
|---|---|---|
| Confirms a payment with a **signed webhook**, and retries when your endpoint fails | [bookingco/partner.yaml](partners/bookingco/partner.yaml) | [test_signed_webhook.py](test_signed_webhook.py) |
| Announces **new reservations with a webhook** nobody asked for, behind OAuth, to a service that cannot send an imnot header. Also: a **new invented reservation** for each test | [harbourpms/partner.yaml](partners/harbourpms/partner.yaml) | [test_hotel_reservation_webhook.py](test_hotel_reservation_webhook.py) |
| **Limits how fast you may call it**, and you want proof that your code respects it | [tidechannel/partner.yaml](partners/tidechannel/partner.yaml) | [test_respects_rate_limits.py](test_respects_rate_limits.py) |
| Runs an **export in the background**: submit, poll while it is `RUNNING`, download | [staylink/partner.yaml](partners/staylink/partner.yaml) | [test_async_export.py](test_async_export.py) |
| Needs an **OAuth token** and returns a list **page by page with a cursor** | [ratesync/partner.yaml](partners/ratesync/partner.yaml) | [test_oauth_cursor_pagination.py](test_oauth_cursor_pagination.py) |
| Speaks **XML**, in requests and answers | [alderxml/partner.yaml](partners/alderxml/partner.yaml) | [test_xml_api.py](test_xml_api.py) |
| Has **one SOAP URL for every message** (HTNG style): what is inside `<Body>` decides. Also: the **asynchronous answer** to `ReplyTo` | [kestrelpms/partner.yaml](partners/kestrelpms/partner.yaml) | [test_soap_single_url.py](test_soap_single_url.py) |
| Answers **`503` or `429`** and then recovers | [flakyco/partner.yaml](partners/flakyco/partner.yaml) | [test_failures_and_rate_limits.py](test_failures_and_rate_limits.py) |

All eight partners are fictional.

## Using one

1. `pip install imnot pytest` (the test also needs `httpx`, which comes with imnot).
2. Copy the partner folder into the `partners/` directory next to your `pytest.ini` / `pyproject.toml`,
   and the test into your tests.
3. Run `pytest`. The plugin starts imnot for the run; there is nothing else to set up
   ([pytest.md](../pytest.md)).

In each test, one function stands in for your code (`download_export`, `fetch_all_rates`,
`get_with_retries`, or the local webhook receiver). Replace it with a call to yours, pointed at
`imnot_session.base_url`, or [another way to join the session](../pytest.md).

## In Node and Java

The retries and the webhook recipes are also in [Node](node/imnot.test.mjs) and [Java](java/src/test/java/ImnotTest.java),
with the same mocks. See [other-languages.md](../other-languages.md).

## Running them here

```bash
pytest docs/recipes

# Node and Java, against a server that is running
imnot start --stateless --strict --partners-dir docs/recipes/partners &
node --test docs/recipes/node/imnot.test.mjs
mvn -f docs/recipes/java/pom.xml test
```

This folder is laid out like a project that uses imnot: a `pytest.ini`, `partners/` next to it, and the tests.

## Good to know

- The webhook goes to an address on your machine. imnot refuses link-local and cloud metadata
  addresses, nothing else, unless the server sets an allowlist ([callback reference](../../partners/README.md#pattern-callback)).
- `fail.first_n`, `rate_limit` and `pending.times` start from zero for each test (each session, each new id).
- Every option used here is in the [partner YAML reference](../../partners/README.md).
