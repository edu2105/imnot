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

import functools
import json
import uuid
from collections.abc import Mapping
from typing import Any

import httpx

SESSION_HEADER = "X-Imnot-Session"
FIRE_TIMEOUT = 300.0  # a webhook is answered after its last attempt, waits between retries included


class ImnotError(Exception):
    """The imnot server could not be reached, or answered an admin call with an error."""


class ImnotEntity(Mapping):
    """Something generated from ``entities:`` in the YAML. Read its values like a dict: ``reservation["id"]``."""

    def __init__(self, create: Any, values: dict[str, Any], variant: str | None, item: dict[str, Any]) -> None:
        self._create, self._given, self.variant = create, values, variant
        self.seed: str = item["seed"]
        self.fields: dict[str, Any] = item["values"]
        self.payloads: dict[str, Any] = item["payloads"]

    def __getitem__(self, name: str) -> Any:
        return self.fields[name]

    def __iter__(self) -> Any:
        return iter(self.fields)

    def __len__(self) -> int:
        return len(self.fields)

    def __repr__(self) -> str:
        return f"ImnotEntity(seed={self.seed!r}, {self.fields!r})"  # in a failed test, how to get it again

    def update(self, variant: str | None = None, **values: Any) -> ImnotEntity:
        """The same entity, changed: by *variant* (default: the one it has) or by *values*. The mock answers with it."""
        return self._create(variant=variant or self.variant, seed=self.seed, **{**self._given, **values})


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

    def create(
        self,
        partner: str,
        entity: str,
        variant: str | None = None,
        *,
        seed: str | int | None = None,
        session: str | None = None,
        **values: Any,
    ) -> ImnotEntity:
        """Generate an entity of the partner's ``entities:`` and put it in the payloads it belongs to.

        *values* replace the generated ones. The same *seed* gives the same entity.
        """
        body = {"variant": variant, "seed": seed, "values": values}
        response = self._call(
            "POST",
            f"/imnot/admin/partners/{partner}/entities/{entity}",
            json={k: v for k, v in body.items() if v is not None},
            headers={SESSION_HEADER: session} if session else {},
        )
        again = functools.partial(self.create, partner, entity, session=session)
        return ImnotEntity(again, values, variant, response.json()["items"][0])

    def fire_webhook(
        self,
        partner: str,
        datapoint: str,
        url: str | None = None,
        *,
        payload: Any = None,
        request_id: str | None = None,
        session: str | None = None,
    ) -> dict[str, Any]:
        """Send a ``callback`` datapoint's webhook to *url* now, and wait for the receiver's answer.

        *url* defaults to ``webhook.url`` in the YAML, *payload* to the uploaded one. Pass the
        ``request_id`` of an earlier result to deliver the same event again.

        Returns ``{"status": "delivered" | "failed" | "refused", "request_id", "url", "attempts"}``, with one
        ``{"status": <code>}`` or ``{"error": <text>}`` per attempt. A receiver that fails is a result, not
        an ``ImnotError``.
        """
        fields = {"url": url, "payload": payload, "request_id": request_id}
        return self._call(
            "POST",
            f"/imnot/admin/{partner}/{datapoint}/callback/fire",
            json={k: v for k, v in fields.items() if v is not None},
            headers={SESSION_HEADER: session} if session else {},
            timeout=FIRE_TIMEOUT,
        ).json()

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

    def rate_limits(self, partner: str | None = None, *, session: str | None = None) -> list[dict[str, Any]]:
        """How close the requests came to every ``rate_limit``: ``GET /imnot/admin/rate-limits``."""
        params = {k: v for k, v in {"partner": partner, "session": session}.items() if v is not None}
        return self._call("GET", "/imnot/admin/rate-limits", params=params).json()

    def assert_within_rate_limits(self, partner: str | None = None, *, session: str | None = None) -> None:
        """Fail (AssertionError) if any rate limit was exceeded, or if no request was counted against one."""
        report = self.rate_limits(partner, session=session)
        if not report:
            raise AssertionError(
                "imnot: no request was counted against a rate limit, so there is nothing to check. "
                "Does the partner have a rate_limit: or rate_limits: block, and did your code call it?"
            )
        problems = []
        for entry in (e for e in report if e["exceeded"]):
            by = ", ".join(f"{k}={v}" for k, v in entry["by"].items())
            first = entry["exceeded_by"][0]
            problems.append(
                f"- {entry['partner']} '{entry['rule']}' ({entry['description']}{'; ' + by if by else ''}): "
                f"{entry['exceeded']} of {entry['requests']} requests over the limit; peak {entry['peak']} of "
                f"{entry['limit']} at {entry['peak_at']}; first: {first['request']} at {first['at']}"
            )
        if problems:
            raise AssertionError("imnot: rate limit exceeded\n" + "\n".join(problems))

    def reset_rate_limits(self, session: str | None = None) -> None:
        """Start every rate limit again, or only one session's."""
        self._call("DELETE", "/imnot/admin/rate-limits", params={"session": session} if session else {})

    def clear_requests(self, session: str | None = None) -> int:
        """Clear the journal, or only one session's entries. Returns how many were deleted."""
        params = {"session": session} if session else {}
        return self._call("DELETE", "/imnot/admin/requests", params=params).json()["deleted"]

    def reset_faults(self) -> None:
        """Reset every ``fail.first_n`` counter. Server-wide: it affects tests running in parallel."""
        self._call("DELETE", "/imnot/admin/faults")


class ImnotSession:
    """One session. The system under test joins it in any of three ways:

    - ``base_url`` as the API's base URL: nothing else to change;
    - ``url`` as the base URL and ``api_key`` as the API key, token or OAuth client secret;
    - ``url`` as the base URL and ``headers`` on every request.

    A request in a session only sees payloads set in that session: there is
    no fallback to the global payload or to ``payloads/`` files. Use ``use_global`` to copy one in.
    """

    def __init__(self, client: ImnotClient, session_id: str) -> None:
        self.client = client
        self.id = session_id
        self.url = client.url
        self.base_url = f"{client.url}/imnot/s/{session_id}"
        self.api_key = f"imnot_{session_id}"
        self.headers = {SESSION_HEADER: session_id}

    def set_payload(self, partner: str, datapoint: str, data: Any) -> None:
        """Upload this session's payload for a datapoint. One session can cover several datapoints."""
        path = f"/imnot/admin/{partner}/{datapoint}/payload/session"
        self.client._call("POST", path, json=data, headers=self.headers)

    def use_global(self, partner: str, datapoint: str) -> None:
        """Copy the datapoint's global payload (or its ``payloads/`` file) into this session."""
        self.set_payload(partner, datapoint, self.client.get_payload(partner, datapoint))

    def create(
        self, partner: str, entity: str, variant: str | None = None, *, seed: str | int | None = None, **values: Any
    ) -> ImnotEntity:
        """Generate an entity in this session (see ``ImnotClient.create``)."""
        return self.client.create(partner, entity, variant, seed=seed, session=self.id, **values)

    def fire_webhook(
        self,
        partner: str,
        datapoint: str,
        url: str | None = None,
        *,
        payload: Any = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Send the webhook with this session's payload (see ``ImnotClient.fire_webhook``)."""
        return self.client.fire_webhook(
            partner, datapoint, url, payload=payload, request_id=request_id, session=self.id
        )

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

    def rate_limits(self, partner: str | None = None) -> list[dict[str, Any]]:
        """This session's requests against every ``rate_limit`` (see ``ImnotClient.rate_limits``)."""
        return self.client.rate_limits(partner, session=self.id)

    def assert_within_rate_limits(self, partner: str | None = None) -> None:
        """Fail if this session's requests exceeded a rate limit (see ``ImnotClient``)."""
        self.client.assert_within_rate_limits(partner, session=self.id)

    def delete(self) -> None:
        """Drop this session's payloads. Fine to call when none were set."""
        self.client._call("DELETE", f"/imnot/admin/sessions/{self.id}", ok=(404,))
