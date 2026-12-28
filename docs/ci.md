# Running imnot in CI

Three ways, from least to most setup. All of them run imnot **stateless** (nothing written to disk)
and **strict** (a broken `partner.yaml` fails the job instead of answering `404`).

| Your tests are in… | Use |
|---|---|
| Python with pytest | [The pytest plugin](#python-with-pytest): no Docker, no extra step |
| Any language, on GitHub Actions | [A `docker run` step](#any-language-a-docker-run-step) |
| Python, and you want the container managed by the tests | [testcontainers](#python-with-testcontainers) |

## Python with pytest

Nothing to start: the plugin that comes with `pip install imnot` runs the server for the test run
([pytest.md](pytest.md)).

```yaml
# .github/workflows/tests.yml
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install imnot pytest          # plus your project and its dependencies
      - run: pytest
```

## Any language: a `docker run` step

Start the published image **after** the checkout, with your `partners/` directory mounted. (A
`services:` container starts before the checkout, so it cannot see the files of your repository.)

```yaml
# .github/workflows/tests.yml
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Start imnot
        run: |
          docker run -d --name imnot -p 127.0.0.1:8000:8000 \
            -v "$PWD/partners:/app/partners:ro" \
            -e IMNOT_STATELESS=1 -e IMNOT_STRICT=1 \
            ghcr.io/edu2105/imnot:1.14.0
          curl -fsS --retry 30 --retry-delay 1 --retry-all-errors http://127.0.0.1:8000/healthz

      - name: Run the tests
        run: ./run-my-tests.sh               # npm test, mvn verify, go test ./...
        env:
          STAYLINK_BASE_URL: http://127.0.0.1:8000   # whatever variable your code reads

      - name: imnot logs
        if: failure()
        run: docker logs imnot
```

- Pin the image version (the one on [PyPI](https://pypi.org/project/imnot/), e.g. `:1.14.0`), not `:latest`, so a new release does not change your CI.
- If `partners/` has a problem, the container exits, the `curl` step fails and `docker logs imnot`
  shows the validator's message.
- The port is published on `127.0.0.1` only. There is no admin key here; do not publish the port
  on a shared network without `-e IMNOT_ADMIN_KEY=…` ([admin-api.md](admin-api.md#securing-admin-endpoints)).
- There are classes to copy for Node and Java in [other-languages.md](other-languages.md). In any language, the admin API is plain HTTP: upload an answer with
  `POST /imnot/admin/{partner}/{datapoint}/payload/session`, point your code at
  `http://127.0.0.1:8000/imnot/s/<returned id>` (or send the id [another way](patterns.md#session-isolation)), and read what your code sent from `GET /imnot/admin/requests?session=<id>`
  ([admin-api.md](admin-api.md)).
- Pytest against this container instead of a local server: `pytest --imnot-url http://127.0.0.1:8000`.

The same `docker run` line works on any CI that has Docker, and on your machine.

## Python with testcontainers

If you would rather have the tests own the container, override the plugin's `imnot` fixture in your
`conftest.py`; `imnot_session` keeps working on top of it.

```python
# conftest.py    (pip install imnot pytest testcontainers)
import time
from pathlib import Path

import pytest
from testcontainers.core.container import DockerContainer

from imnot.client import ImnotClient, ImnotError

PARTNERS = Path(__file__).parent / "partners"


@pytest.fixture(scope="session")
def imnot():
    container = (
        DockerContainer("ghcr.io/edu2105/imnot:1.14.0")
        .with_env("IMNOT_STATELESS", "1")
        .with_env("IMNOT_STRICT", "1")
        .with_volume_mapping(str(PARTNERS), "/app/partners", "ro")
        .with_exposed_ports(8000)
    )
    with container:
        url = f"http://{container.get_container_host_ip()}:{container.get_exposed_port(8000)}"
        with ImnotClient(url) as client:
            wait_until_ready(client, container)
            yield client


def wait_until_ready(client, container, attempts=100):
    for _ in range(attempts):
        try:
            return client.health()
        except ImnotError:
            time.sleep(0.1)
    stdout, stderr = container.get_logs()    # a broken partner.yaml shows up here (--strict)
    raise RuntimeError(f"imnot did not answer at {client.url}\n{stdout.decode()}{stderr.decode()}")
```

One limit: the host port is only known after the container starts, so the absolute `next` /
`previous` links of `page_number_url` pagination point at the default `http://localhost:8000`. If you
use that style, publish a fixed port and set `IMNOT_BASE_URL` to match, or use the pytest plugin.

Use the same version for the image and for `pip install imnot` (the client is part of the package).
