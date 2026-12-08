"""Recipe: an export you submit, poll until it is done, and then download.

Mock: partners/staylink/partner.yaml. `download_export` stands in for your code.
"""

import time

import httpx


def download_export(api: httpx.Client, month: str, max_polls: int = 10) -> list[dict]:
    """Submit an export, wait for it, return its rows."""
    export_id = api.post("/staylink/v1/exports", json={"month": month}).json()["export_id"]
    for _ in range(max_polls):
        status = api.get(f"/staylink/v1/exports/{export_id}/status")
        if status.json()["state"] == "DONE":
            return api.get(f"/staylink/v1/exports/{export_id}/rows").json()["rows"]
        time.sleep(float(status.headers.get("Retry-After", 1)))
    raise TimeoutError(f"export {export_id} not ready after {max_polls} polls")


def test_export_is_downloaded_once_it_is_done(imnot_session):
    rows = [{"reservation": "R1", "nights": 2}, {"reservation": "R2", "nights": 5}]
    imnot_session.set_payload("staylink", "export", {"rows": rows})

    with httpx.Client(base_url=imnot_session.url, headers=imnot_session.headers) as api:
        assert download_export(api, "2026-11") == rows

    # The mock answered RUNNING twice, so the client had to ask three times; newest request first
    sent = [(r["method"], r["path"].rsplit("/", 1)[-1]) for r in imnot_session.requests()]
    assert sent == [("GET", "rows"), ("GET", "status"), ("GET", "status"), ("GET", "status"), ("POST", "exports")]
    assert imnot_session.requests(method="POST")[0]["json"] == {"month": "2026-11"}


def test_a_client_that_gives_up_too_early_fails(imnot_session):
    imnot_session.set_payload("staylink", "export", {"rows": []})

    with httpx.Client(base_url=imnot_session.url, headers=imnot_session.headers) as api:
        try:
            download_export(api, "2026-11", max_polls=2)
        except TimeoutError:
            pass
        else:
            raise AssertionError("two polls should not be enough: the export is RUNNING twice")
