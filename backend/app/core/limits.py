"""Request limits for a small single-instance host: per-client rate limits and a cap on concurrent heavy computations.

Kept in process memory on purpose (the API runs as one process on one instance). Counters reset on restart, which only ever
loosens a limit for a short while; they never block a legitimate user for longer than their window.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from fastapi import HTTPException, Request

from app.core.config import get_settings

_lock = threading.Lock()
_hits: dict[tuple[str, str], deque[float]] = {}
_last_sweep = 0.0


def client_ip(request: Request) -> str:
    """The caller's address. Behind a proxy (Render) the socket peer is the proxy, so with QSMF_PROXY_HOPS=n the address is taken
    n entries from the right of X-Forwarded-For: those entries were appended by proxies we trust, anything further left the client
    could have written itself."""
    hops = get_settings().proxy_hops
    if hops > 0:
        chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(chain) >= hops:
            return chain[-hops]
    return request.client.host if request.client else "unknown"


def _sweep(now: float) -> None:
    """Drop clients with no recent hits so the table cannot grow without bound."""
    global _last_sweep
    if now - _last_sweep < 60:
        return
    _last_sweep = now
    for key in [k for k, q in _hits.items() if not q or now - q[-1] > 3600]:
        del _hits[key]


def hit(bucket: str, key: str, limit: int, window: float) -> None:
    """Record one request; raise 429 when `key` has made more than `limit` requests to `bucket` in the last `window` seconds."""
    now = time.monotonic()
    with _lock:
        _sweep(now)
        q = _hits.setdefault((bucket, key), deque())
        while q and now - q[0] >= window:
            q.popleft()
        if len(q) >= limit:
            retry = int(window - (now - q[0])) + 1
            raise HTTPException(429, "too many requests; please wait a moment and try again", headers={"Retry-After": str(retry)})
        q.append(now)


def rate_limit(bucket: str, limit: int, window: float) -> Callable[[Request], None]:
    """FastAPI dependency: `dependencies=[Depends(rate_limit("portfolio", 30, 60))]`."""
    def dep(request: Request) -> None:
        if get_settings().rate_limits:
            hit(bucket, client_ip(request), limit, window)
    return dep


_heavy: threading.BoundedSemaphore | None = None
_heavy_init = threading.Lock()


def _heavy_sem() -> threading.BoundedSemaphore:
    global _heavy
    with _heavy_init:
        if _heavy is None:
            _heavy = threading.BoundedSemaphore(max(1, get_settings().max_heavy_requests))
        return _heavy


@contextmanager
def heavy_slot(wait: float = 10.0) -> Iterator[None]:
    """Bound how many memory-hungry computations run at once. Waits briefly for a slot, then answers 503 instead of piling up."""
    sem = _heavy_sem()
    if not sem.acquire(timeout=wait):
        raise HTTPException(503, "the server is busy with other calculations; please try again in a few seconds", headers={"Retry-After": "5"})
    try:
        yield
    finally:
        sem.release()


def heavy(request: Request) -> Iterator[None]:
    """FastAPI dependency form of heavy_slot."""
    with heavy_slot():
        yield


def reset() -> None:
    """For tests."""
    global _heavy
    with _lock:
        _hits.clear()
    _heavy = None
