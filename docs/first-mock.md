# Your first mock in 5 minutes

You will mock one endpoint of an API your code calls, make it answer what you want, and check what
your code sent to it. Requires Python 3.11+.

Two words first:

- **Partner**: the external API you are mocking (a payment provider, a booking system). One folder, one YAML file.
- **Datapoint**: one resource of that API (reservations, charges, a token). It has its own answer and its own URLs.

## 1. Install

```bash
pip install imnot        # in your project's virtualenv, or: pipx install imnot
```

## 2. Describe the endpoint

Say your code calls `GET /staylink/v1/reservations/{id}` on a (fictional) StayLink API. Create two files:

```
partners/
└── staylink/
    ├── partner.yaml
    └── payloads/
        └── reservation.json
```

`partners/staylink/partner.yaml` says which URL exists:

```yaml
partner: staylink
datapoints:
  - name: reservation
    pattern: fetch                # a GET that returns a stored answer
    endpoints:
      - method: GET
        path: /staylink/v1/reservations/{id}
        response:
          status: 200
```

`partners/staylink/payloads/reservation.json` is what it answers:

```json
{"reservationId": "R1", "status": "CONFIRMED", "nights": 2}
```

## 3. Start it and call it

```bash
imnot start
```

(It creates `imnot.toml`, `imnot.db` and `logs/` next to `partners/`: add them to your `.gitignore`. Or run
`imnot start --stateless`, which writes nothing.)

In another terminal:

```bash
curl http://localhost:8000/staylink/v1/reservations/R1
# {"reservationId":"R1","status":"CONFIRMED","nights":2}
```

That is a working mock. Point your code's base URL at `http://localhost:8000` and it will get that
answer. The admin UI at <http://localhost:8000/imnot/admin/ui> shows the partner and lets you try it.

## 4. Change the answer without touching the files

Upload another answer while the server runs:

```bash
curl -X POST http://localhost:8000/imnot/admin/staylink/reservation/payload \
     -H "Content-Type: application/json" \
     -d '{"reservationId": "R1", "status": "CANCELLED", "nights": 2}'

curl http://localhost:8000/staylink/v1/reservations/R1
# {"reservationId":"R1","status":"CANCELLED","nights":2}
```

## 5. See what your code sent

Every request to the mock is recorded:

```bash
curl "http://localhost:8000/imnot/admin/requests?partner=staylink&limit=1"
```

```json
[{"method": "GET", "path": "/staylink/v1/reservations/R1", "status": 200, "body": "", "...": "..."}]
```

## 6. Use it in a test

With pytest there is nothing to start by hand: the plugin that comes with imnot runs the server and
gives each test its own answers.

```python
import httpx

def test_cancelled_reservation(imnot_session):
    imnot_session.set_payload("staylink", "reservation", {"reservationId": "R1", "status": "CANCELLED"})

    # your code goes here; it needs imnot_session.url and imnot_session.headers
    response = httpx.get(f"{imnot_session.url}/staylink/v1/reservations/R1", headers=imnot_session.headers)

    assert response.json()["status"] == "CANCELLED"
    assert imnot_session.requests()[0]["path"] == "/staylink/v1/reservations/R1"
```

```bash
pip install pytest && pytest
```

More in [pytest.md](pytest.md). For other languages, or to run imnot in CI, see [ci.md](ci.md).

## Where to go next

| I need… | Look at |
|---|---|
| A token endpoint, a submit-then-poll flow, a webhook, a paginated list | The six patterns, each with a copy-paste example: [patterns.md](patterns.md) |
| Three complete partners to read or edit | `imnot init` |
| A slow or failing endpoint, required fields, rate limits | [partners/README.md](../partners/README.md) (the full reference: use it as a lookup, not as reading) |
| Every admin endpoint | [admin-api.md](admin-api.md) |
| To check a file before starting | `imnot validate` |
