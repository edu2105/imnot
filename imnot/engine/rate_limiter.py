"""
Rate limiting: counts requests against the rules of ``rate_rules.py``, answers like a partner that limits,
and keeps the numbers that say whether the client stayed within them (``RateLimiter.report``).

``with_rate_limits`` wraps a handler outside its ``delay_ms`` / ``fail:``, like the gateway in front of an API:
a rejected request costs the partner nothing, and a slow answer holds its concurrency slot.

Every rule that applies to a request is checked before any of them counts it, with no ``await`` in between:
a request one rule rejects does not use up the others. State is in memory, per rule, session and ``by:``
values, for at most ``MAX_COUNTERS`` of them; ``DELETE /imnot/admin/rate-limits`` or a restart resets it.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import formatdate
from typing import Any, Callable

from fastapi import Request
from fastapi.responses import Response

from imnot.engine.errors import rate_limit_response, render_headers
from imnot.engine.journal import is_secret_name
from imnot.engine.limits import MAX_COUNTERS
from imnot.engine.rate_rules import RateRule
from imnot.engine.templating import lookup

_http_logger = logging.getLogger("imnot.http")

MAX_WINDOW_ENTRIES = 100_000  # requests one sliding_window remembers; past that it forgets the oldest
MAX_SAMPLES = 10  # over-limit requests listed per entry of the report
_EPSILON = 1e-9
_CREDENTIAL_HEADERS = ("authorization", "x-api-key", "api-key", "x-auth-token", "x-app-key")


# ---------------------------------------------------------------------------
# Algorithms: check() looks, commit() counts
# ---------------------------------------------------------------------------


@dataclass
class Verdict:
    allowed: bool
    used: float  # how much would be in use with this request
    remaining: float  # what is left after it (or now, when it is rejected)
    reset_after: float  # seconds until everything is available again (fixed window: until it restarts)
    retry_after: float = 0.0  # seconds until this same request would be allowed
    wait: float = 0.0  # leaky_bucket: seconds in the queue


class _SlidingWindow:
    def __init__(self, rule: RateRule) -> None:
        self.rule = rule
        self.log: deque[tuple[float, int]] = deque()
        self.total = 0

    def check(self, now: float, cost: int) -> Verdict:
        while self.log and self.log[0][0] <= now - self.rule.per:
            self.total -= self.log.popleft()[1]
        limit, used = self.rule.limit, self.total + cost
        if used <= limit:
            return Verdict(True, used, limit - used, self.rule.per)
        retry, excess = self.rule.per, used - limit
        for at, spent in self.log:
            excess -= spent
            if excess <= 0:
                retry = at + self.rule.per - now
                break
        reset = self.log[-1][0] + self.rule.per - now if self.log else self.rule.per
        return Verdict(False, used, max(0, limit - self.total), reset, retry)

    def commit(self, now: float, cost: int) -> None:
        self.log.append((now, cost))
        self.total += cost
        if len(self.log) > MAX_WINDOW_ENTRIES:
            self.total -= self.log.popleft()[1]


class _FixedWindow:
    def __init__(self, rule: RateRule) -> None:
        self.rule = rule
        self.start: float | None = None
        self.count = 0

    def check(self, now: float, cost: int) -> Verdict:
        per, limit = self.rule.per, self.rule.limit
        if self.rule.window == "clock":
            start = math.floor(now / per) * per  # from the epoch: "1d" restarts at midnight UTC
        elif self.start is None or now >= self.start + per:
            start = now
        else:
            start = self.start
        if start != self.start:
            self.start, self.count = start, 0
        used, left = self.count + cost, start + per - now
        if used <= limit:
            return Verdict(True, used, limit - used, left)
        return Verdict(False, used, max(0, limit - self.count), left, left)

    def commit(self, now: float, cost: int) -> None:
        self.count += cost


class _SlidingCounter:
    def __init__(self, rule: RateRule) -> None:
        self.rule = rule
        self.index: int | None = None
        self.current = self.previous = 0

    def check(self, now: float, cost: int) -> Verdict:
        per, limit = self.rule.per, self.rule.limit
        index = math.floor(now / per)
        if self.index != index:
            self.previous = self.current if self.index == index - 1 else 0
            self.index, self.current = index, 0
        into = now - index * per
        weighted = self.previous * (1 - into / per) + self.current
        used, reset = weighted + cost, 2 * per - into
        if used <= limit + _EPSILON:
            return Verdict(True, used, limit - used, reset)
        room = limit - self.current - cost
        if room >= 0:  # enough once the previous window weighs less
            retry = per * (1 - room / self.previous) - into
        elif cost <= limit:  # only in the next window, when the current one is the previous
            retry = per - into + per * (1 - (limit - cost) / self.current)
        else:
            retry = per
        return Verdict(False, used, max(0, limit - weighted), reset, retry)

    def commit(self, now: float, cost: int) -> None:
        self.current += cost


class _TokenBucket:
    def __init__(self, rule: RateRule) -> None:
        self.rule = rule
        self.tokens = float(rule.burst)
        self.at: float | None = None

    def check(self, now: float, cost: int) -> Verdict:
        rate = self.rule.limit / self.rule.per
        if self.at is not None and now > self.at:
            self.tokens = min(self.rule.burst, self.tokens + (now - self.at) * rate)
        self.at = now if self.at is None else max(now, self.at)
        left = self.tokens - cost
        used, full = self.rule.burst - left, (self.rule.burst - left) / rate
        if left >= -_EPSILON:
            return Verdict(True, used, max(0, left), full)
        return Verdict(False, used, max(0, self.tokens), (self.rule.burst - self.tokens) / rate, -left / rate)

    def commit(self, now: float, cost: int) -> None:
        self.tokens -= cost


class _LeakyBucket:
    """A queue that lets one request out every per/limit seconds; the caller waits for its turn."""

    def __init__(self, rule: RateRule) -> None:
        self.rule = rule
        self.next = 0.0

    def check(self, now: float, cost: int) -> Verdict:
        interval = self.rule.per / self.rule.limit
        wait = max(0.0, self.next - now)
        longest = self.rule.burst * interval
        used = math.ceil(wait / interval - _EPSILON) + cost
        if wait <= longest + _EPSILON:
            left = max(0, math.floor((longest - wait) / interval + _EPSILON))
            return Verdict(True, used, left, wait + cost * interval, wait=wait)
        return Verdict(False, used, 0, wait, wait - longest)

    def commit(self, now: float, cost: int) -> None:
        self.next = max(now, self.next) + cost * self.rule.per / self.rule.limit


class _Concurrency:
    def __init__(self, rule: RateRule) -> None:
        self.rule = rule
        self.active = 0

    def check(self, now: float, cost: int) -> Verdict:
        used = self.active + cost
        if used <= self.rule.limit:
            return Verdict(True, used, self.rule.limit - used, 1)
        return Verdict(False, used, max(0, self.rule.limit - self.active), 1, 1)

    def commit(self, now: float, cost: int) -> None:
        self.active += cost

    def release(self, cost: int) -> None:
        self.active -= cost


_STATES: dict[str, Callable[[RateRule], Any]] = {
    "sliding_window": _SlidingWindow,
    "sliding_counter": _SlidingCounter,
    "fixed_window": _FixedWindow,
    "token_bucket": _TokenBucket,
    "leaky_bucket": _LeakyBucket,
    "concurrency": _Concurrency,
}


# ---------------------------------------------------------------------------
# Limiter: state and statistics
# ---------------------------------------------------------------------------


@dataclass
class _Entry:
    """One rule, for one session and one set of ``by:`` values."""

    rule: RateRule
    state: Any
    blocked_until: float = 0.0
    retry_at: float = 0.0  # when the last rejected request was told to come back
    requests: int = 0
    exceeded: int = 0
    early_retries: int = 0
    peak: float = 0.0
    peak_at: float = 0.0
    samples: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Check:
    rule: RateRule
    verdict: Verdict
    entry: _Entry
    cost: int


_Key = tuple[str, str, str, str | None, tuple]  # partner, rule scope, rule name, session, by: values


class RateLimiter:
    def __init__(self) -> None:
        self._entries: dict[_Key, _Entry] = {}

    def _entry(self, partner: str, rule: RateRule, session_id: str | None, by: tuple) -> _Entry:
        key = (partner, rule.scope, rule.name, session_id, by)
        entry = self._entries.get(key)
        if entry is None:
            if len(self._entries) >= MAX_COUNTERS:
                del self._entries[next(iter(self._entries))]
            entry = self._entries[key] = _Entry(rule, _STATES[rule.algorithm](rule))
        return entry

    def check(
        self,
        partner: str,
        rules: list[tuple[RateRule, tuple, int]],
        now: float,
        session_id: str | None = None,
        request: str = "",
    ) -> tuple[bool, list[Check]]:
        """Count one request against *rules*, each with its ``by:`` values and cost. One ``Check`` per rule."""
        checks = []
        for rule, by, cost in rules:
            entry = self._entry(partner, rule, session_id, by)
            verdict = entry.state.check(now, cost)
            if rule.enforce and now < entry.blocked_until:
                left = entry.blocked_until - now
                verdict = Verdict(False, verdict.used, 0, left, left)
            checks.append(Check(rule, verdict, entry, cost))
        allowed = all(c.verdict.allowed or not c.rule.enforce for c in checks)

        for c in checks:
            entry, verdict = c.entry, c.verdict
            entry.requests += 1
            if now < entry.retry_at:
                entry.early_retries += 1
            # An observed rule counts what it would have rejected: the partner's own counter is not there to stop it.
            if allowed or not c.rule.enforce or c.rule.count_rejected:
                entry.state.commit(now, c.cost)
            if verdict.used > entry.peak:
                entry.peak, entry.peak_at = verdict.used, now
            if verdict.allowed:
                continue
            entry.exceeded += 1
            if len(entry.samples) < MAX_SAMPLES:
                entry.samples.append({"at": _iso(now), "request": request, "used": _round(verdict.used)})
            if c.rule.enforce:
                if c.rule.block_for and now >= entry.blocked_until:
                    entry.blocked_until = now + c.rule.block_for
                    verdict.retry_after = verdict.reset_after = c.rule.block_for
                entry.retry_at = now + verdict.retry_after
            _http_logger.debug(
                "Rate limit '%s' exceeded by %s: used=%s limit=%s retry_after=%s enforced=%s",
                c.rule.name,
                request,
                verdict.used,
                c.rule.capacity,
                verdict.retry_after,
                c.rule.enforce,
            )
        return allowed, checks

    @staticmethod
    def release(checks: list[Check]) -> None:
        """The request ended: give its concurrency slots back."""
        for c in checks:
            if c.rule.algorithm == "concurrency":
                c.entry.state.release(c.cost)

    def report(self, partner: str | None = None, session_id: str | None = None) -> list[dict[str, Any]]:
        """How close every rule came to its limit, one entry per rule, session and ``by:`` values."""
        out = []
        for (owner, _, _, session, by), entry in self._entries.items():
            rule = entry.rule
            if (partner is not None and owner != partner) or (session_id is not None and session != session_id):
                continue
            out.append(
                {
                    "partner": owner,
                    "scope": rule.scope,
                    "rule": rule.name,
                    "algorithm": rule.algorithm,
                    "limit": rule.capacity,
                    "description": rule.text,
                    "enforced": rule.enforce,
                    "session_id": session,
                    "by": dict(zip(rule.by, by)),
                    "status": "exceeded" if entry.exceeded else "ok",
                    "requests": entry.requests,
                    "peak": _round(entry.peak),
                    "peak_at": _iso(entry.peak_at),
                    "exceeded": entry.exceeded,
                    "early_retries": entry.early_retries,
                    "exceeded_by": list(entry.samples),
                }
            )
        return out

    def reset(self, partner: str | None = None, session_id: str | None = None) -> int:
        """Forget the state and numbers of a partner, a session or everything. Returns how many entries went."""
        keys = [
            k
            for k in self._entries
            if (partner is None or k[0] == partner) and (session_id is None or k[3] == session_id)
        ]
        for key in keys:
            del self._entries[key]
        return len(keys)


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="milliseconds")


def _round(value: float) -> int | float:
    rounded = round(value, 2)
    return int(rounded) if rounded == int(rounded) else rounded


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


def _fingerprint(value: str) -> str:
    """Tells credentials apart in the report without showing them."""
    return "sha256:" + hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:12]


def _by_value(source: str, request: Request, context: dict[str, Any], endpoint: str) -> str | None:
    if source == "endpoint":
        return endpoint
    if source == "ip":
        return request.client.host if request.client else None
    if source == "credential":
        value = next((request.headers[h] for h in _CREDENTIAL_HEADERS if h in request.headers), None)
        return None if value is None else _fingerprint(value)
    value = lookup(context, source)
    if value is None:
        return None
    text = str(value)
    # A header may be a credential under any name, so only its fingerprint is kept when the name says so.
    return _fingerprint(text) if is_secret_name(source.split(".")[-1]) else text[:128]


def _cost(source: Any, context: dict[str, Any]) -> int:
    if isinstance(source, int):
        return source
    try:
        return max(0, int(lookup(context, source)))
    except (TypeError, ValueError, OverflowError):
        return 1  # missing or not a number: an ordinary request


def with_rate_limits(
    handler: Callable, partner: str, endpoint: str, rules: list[RateRule], limiter: RateLimiter, cost: Any = 1
) -> Callable:
    """Return *handler* behind *rules* (*endpoint* is ``"METHOD /path"``), or *handler* itself without any."""
    rules = [r for r in rules if not r.only or endpoint in r.only]
    if not rules:
        return handler
    sources = [s for r in rules for s in r.by] + ([cost] if isinstance(cost, str) else [])
    needs_body = any(s.startswith("body.") for s in sources)

    @functools.wraps(handler)  # keeps the signature FastAPI inspects (request, background_tasks, …)
    async def limited(**kwargs: Any) -> Any:
        request: Request = kwargs["request"]
        body: Any = None
        if needs_body:
            try:
                body = await request.json()
            except Exception:
                body = None
        context = {
            "path": request.path_params,
            "query": dict(request.query_params),
            "headers": {k.lower(): v for k, v in request.headers.items()},
            "body": body,
        }
        weight = _cost(cost, context)
        now = time.time()
        allowed, checks = limiter.check(
            partner,
            [
                (r, tuple(_by_value(s, request, context, endpoint) for s in r.by), weight if r.unit == "cost" else 1)
                for r in rules
            ],
            now,
            session_id=request.headers.get("X-Imnot-Session") or None,
            request=f"{request.method} {request.url.path}",
        )
        if not allowed:
            limiter.release([c for c in checks if not c.rule.enforce])  # observed rules had counted it as in progress
            worst = max(
                (c for c in checks if c.rule.enforce and not c.verdict.allowed), key=lambda c: c.verdict.retry_after
            )
            return _with_headers(_rejection(worst, now), checks, worst, now)
        try:
            wait = max(c.verdict.wait for c in checks if c.rule.enforce) if any(c.rule.enforce for c in checks) else 0
            if wait > 0:
                await asyncio.sleep(wait)
            response = await handler(**kwargs)
        finally:
            limiter.release(checks)
        tightest = min(checks, key=lambda c: c.verdict.remaining / c.rule.capacity)
        return _with_headers(response, checks, tightest, now)

    return limited


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


def _values(check: Check, now: float) -> dict[str, Any]:
    rule, verdict = check.rule, check.verdict
    reset = math.ceil(now + verdict.reset_after - _EPSILON)
    return {
        "limit": rule.limit,
        "remaining": math.floor(verdict.remaining + _EPSILON),
        "used": math.ceil(verdict.used - _EPSILON),
        "reset": reset,
        "reset_after": max(0, math.ceil(verdict.reset_after - _EPSILON)),
        "reset_iso": datetime.fromtimestamp(reset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "retry_after": 0 if verdict.allowed else max(1, math.ceil(verdict.retry_after - _EPSILON)),
        "rule": rule.name,
        "window": _round(rule.per),
    }


def _rejection(check: Check, now: float) -> Response:
    values = _values(check, now)
    headers = {}
    if check.rule.retry_after == "seconds":
        headers["Retry-After"] = str(values["retry_after"])
    elif check.rule.retry_after == "http-date":
        headers["Retry-After"] = formatdate(math.ceil(now) + values["retry_after"], usegmt=True)
    return rate_limit_response(check.rule.error, f"Rate limit exceeded: {check.rule.text}", values, headers)


def _with_headers(response: Response, checks: list[Check], main: Check, now: float) -> Response:
    """Add the quota headers. The named styles describe one rule: the one that rejected, or the closest to its limit."""
    out: dict[str, str] = {}
    structured = [c for c in checks if c.rule.headers == "ratelimit-structured"]
    if structured:
        out["RateLimit-Policy"] = ", ".join(
            f'"{c.rule.name}";q={c.rule.limit}' + (f";w={math.ceil(c.rule.per)}" if c.rule.per else "")
            for c in structured
        )
        values = [(c.rule.name, _values(c, now)) for c in structured]
        out["RateLimit"] = ", ".join(f'"{name}";r={v["remaining"]};t={v["reset_after"]}' for name, v in values)
    single = [c for c in checks if isinstance(c.rule.headers, str) and c not in structured]
    if single:
        shown = main if main in single else min(single, key=lambda c: c.verdict.remaining / c.rule.capacity)
        v = _values(shown, now)
        prefix = "RateLimit" if shown.rule.headers == "ratelimit" else "X-RateLimit"
        out[f"{prefix}-Limit"] = str(v["limit"])
        out[f"{prefix}-Remaining"] = str(v["remaining"])
        out[f"{prefix}-Reset"] = str(v["reset"] if shown.rule.headers == "x-ratelimit" else v["reset_after"])
    for c in checks:
        if isinstance(c.rule.headers, dict):
            out.update(render_headers(c.rule.headers, _values(c, now)))
    for name, value in out.items():
        if name not in response.headers:  # what the rule's error: block or the endpoint says explicitly wins
            response.headers[name] = value
    return response
