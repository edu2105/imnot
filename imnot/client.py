"""
A small Python client for the imnot admin API, for tests.

    from imnot.client import ImnotClient

    client = ImnotClient("http://127.0.0.1:8000")
    session = client.session()
    session.set_payload("staylink", "reservation", {"hotel": "H1"})
    ...  # run your integration against client.url with session.headers
    assert session.requests()[0]["json"] == {"hotel": "H1"}

It only wraps existing endpoints (see docs/admin-api.md); the pytest fixtures in
``imnot.pytest_plugin`` hand out these same objects.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

SESSION_HEADER = "X-Imnot-Session"


class ImnotError(Exception):
    """The imnot server could not be reached, or answered an admin call with an error."""


class ImnotClient:
    """Talks to one running imnot server. ``admin_key`` is only needed when the server has one."""

    def __init__(self, url: str, admin_key: str | None = None, timeout: float = 10.0) -> None:
        self.url = url.rstrip("/")
        headers = {"Authorization": f"Bearer {admin_key}"} if admin_key else {}
        self._http = httpx.Client(base_url=self.url, headers=headers, timeout=timeout)

    def __enter__(self) -> ImnotClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _call(self, method: str, path: str, *, ok: tuple[int, ...] = (), **kwargs: Any) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ImnotError(f"{method} {self.url}{path} failed: {exc}") from exc
        if response.is_success or response.status_code in ok:
            return response
        try:
            detail = response.json()["detail"]
        except Exception:
            detail = response.text
        raise ImnotError(f"{method} {self.url}{path} returned {response.status_code}: {detail}")

    def health(self) -> dict[str, Any]:
        """``GET /healthz``: version, ``auth_required``, ``stateless``, ``instance``."""
        return self._call("GET", "/healthz").json()

    def session(self, session_id: str | None = None) -> ImnotSession:
        """A session to isolate one test: its own payloads and its own slice of the journal.

        Nothing is created on the server until the first ``set_payload``. Pass ``session_id``
        to choose the id (1-128 of ``A-Z a-z 0-9 . _ : -``), e.g. the test name.
        """
        return ImnotSession(self, session_id or uuid.uuid4().hex)

    def set_payload(self, partner: str, datapoint: str, data: Any) -> None:
        """Upload the global payload of a datapoint: what requests without a session header get."""
        # Never with the session header: this endpoint is the global slot.
        self._call("POST", f"/imnot/admin/{partner}/{datapoint}/payload", json=data)

    def get_payload(self, partner: str, datapoint: str) -> Any:
        """The current global payload of a datapoint (an uploaded one, or its ``payloads/`` file)."""
        return self._call("GET", f"/imnot/admin/{partner}/{datapoint}/payload").json()["payload"]

    def requests(
        self,
        partner: str | None = None,
        datapoint: str | None = None,
        *,
        session: str | None = None,
        method: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """The request journal, newest first: what the system under test sent to the mock routes.

        Each entry is the one of ``GET /imnot/admin/requests`` plus ``json``: the body parsed as
        JSON, or ``None`` when it is empty, truncated or not JSON.
        """
        filters = {"partner": partner, "datapoint": datapoint, "session": session, "method": method, "limit": limit}
        params = {k: v for k, v in filters.items() if v is not None}
        entries: list[dict[str, Any]] = self._call("GET", "/imnot/admin/requests", params=params).json()
        for entry in entries:
            try:
                entry["json"] = json.loads(entry["body"]) if entry.get("body") else None
            except ValueError:
                entry["json"] = None
        return entries

    def clear_requests(self, session: str | None = None) -> int:
        """Clear the journal, or only one session's entries. Returns how many were deleted."""
        params = {"session": session} if session else {}
        return self._call("DELETE", "/imnot/admin/requests", params=params).json()["deleted"]

    def reset_faults(self) -> None:
        """Reset every ``fail.first_n`` counter. Server-wide: it affects tests running in parallel."""
        self._call("DELETE", "/imnot/admin/faults")


class ImnotSession:
    """One ``X-Imnot-Session``. Send ``headers`` with every request of the system under test.

    A request that carries the session header only sees payloads set in that session: there is
    no fallback to the global payload or to ``payloads/`` files. Use ``use_global`` to copy one in.
    """

    def __init__(self, client: ImnotClient, session_id: str) -> None:
        self.client = client
        self.id = session_id
        self.url = client.url
        self.headers = {SESSION_HEADER: session_id}

    def set_payload(self, partner: str, datapoint: str, data: Any) -> None:
        """Upload this session's payload for a datapoint. One session can cover several datapoints."""
        path = f"/imnot/admin/{partner}/{datapoint}/payload/session"
        self.client._call("POST", path, json=data, headers=self.headers)

    def use_global(self, partner: str, datapoint: str) -> None:
        """Copy the datapoint's global payload (or its ``payloads/`` file) into this session."""
        self.set_payload(partner, datapoint, self.client.get_payload(partner, datapoint))

    def requests(
        self,
        partner: str | None = None,
        datapoint: str | None = None,
        *,
        method: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """This session's journal entries, newest first (see ``ImnotClient.requests``)."""
        return self.client.requests(partner, datapoint, session=self.id, method=method, limit=limit)

    def delete(self) -> None:
        """Drop this session's payloads. Fine to call when none were set."""
        self.client._call("DELETE", f"/imnot/admin/sessions/{self.id}", ok=(404,))
