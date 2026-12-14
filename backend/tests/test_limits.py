"""Abuse limits and lock handling. No database needed."""
import subprocess

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core import limits
from app.core.config import get_settings


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    limits.reset()
    yield
    limits.reset()
    get_settings.cache_clear()


def _req(peer: str, xff: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


def test_rate_limit_blocks_after_limit_and_is_per_client():
    for _ in range(3):
        limits.hit("t", "a", 3, 60)
    with pytest.raises(HTTPException) as e:
        limits.hit("t", "a", 3, 60)
    assert e.value.status_code == 429 and int(e.value.headers["Retry-After"]) >= 1
    limits.hit("t", "b", 3, 60)  # another client is unaffected
    limits.hit("other", "a", 3, 60)  # and so is another bucket


def test_rate_limit_window_expires(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    for _ in range(2):
        limits.hit("t", "a", 2, 10)
    now[0] += 11
    limits.hit("t", "a", 2, 10)


def test_client_ip_ignores_forwarded_header_unless_proxies_are_trusted(monkeypatch):
    monkeypatch.setenv("QSMF_PROXY_HOPS", "0")
    get_settings.cache_clear()
    assert limits.client_ip(_req("10.0.0.1", "6.6.6.6")) == "10.0.0.1"
    monkeypatch.setenv("QSMF_PROXY_HOPS", "1")
    get_settings.cache_clear()
    # the client wrote 6.6.6.6 itself; the proxy appended the real address on the right
    assert limits.client_ip(_req("10.0.0.1", "6.6.6.6, 203.0.113.9")) == "203.0.113.9"


def test_heavy_slots_are_bounded(monkeypatch):
    monkeypatch.setenv("QSMF_MAX_HEAVY_REQUESTS", "1")
    get_settings.cache_clear()
    with limits.heavy_slot():
        with pytest.raises(HTTPException) as e, limits.heavy_slot(wait=0.01):
            pass
        assert e.value.status_code == 503
    with limits.heavy_slot(wait=0.01):  # released after use
        pass


def test_admin_refresh_releases_lock_when_a_step_cannot_start(monkeypatch):
    from app.api import admin

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("pipeline", 1)

    monkeypatch.setattr(admin.subprocess, "run", boom)
    assert admin._lock.acquire(blocking=False)
    admin._state["running"] = True
    admin._run()
    assert admin._state["running"] is False and admin._state["ok"] is False and admin._state["failed_step"] == "recent"
    assert admin._lock.acquire(blocking=False)  # free again
    admin._lock.release()


def test_login_failure_table_is_pruned(monkeypatch):
    from app.services import auth

    now = [5000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    auth._fails.clear()
    auth._last_prune = 0.0
    for i in range(50):
        auth._record_failure(f"user{i}@example.com")
    now[0] += auth.WINDOW + 61
    auth._throttle("someone@example.com")
    assert auth._fails == {}


# ------------------------------------------------------------------ backtests left behind by a restart (needs the test database)
def test_interrupted_backtests_are_closed_and_can_be_resubmitted(session, monkeypatch):
    from sqlalchemy import delete

    from app.models import BacktestRun
    from app.services import quant

    session.execute(delete(BacktestRun))
    session.commit()
    req = {"strategy": next(iter(quant.bt.STRATEGIES))}
    cfg, u = quant.validate_request(req)
    h = quant.history_path()
    key = cfg.hash(__import__("json").dumps(u, sort_keys=True) + str(h.stat().st_mtime if h.exists() else 0) + str(quant.store_version()))
    stale = BacktestRun(config_hash=key, request=req, status="running")
    other = BacktestRun(config_hash="x" * 40, request=req, status="queued")
    session.add_all([stale, other])
    session.commit()

    # at startup: anything not running in this process is closed
    assert quant.recover_interrupted(session) == 2
    session.refresh(stale)
    assert stale.status == "failed" and stale.error == quant.INTERRUPTED and stale.finished_at is not None

    # a submit that finds a stale row for its settings starts afresh instead of returning a job that never finishes
    stale.status = "running"
    session.commit()
    started = []
    monkeypatch.setattr(quant.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda self: started.append(args)})())
    monkeypatch.setenv("QSMF_ENABLE_BACKTESTS", "true")
    get_settings.cache_clear()
    run = quant.submit(session, req)
    assert run.id != stale.id and started == [(run.id,)]
    session.refresh(stale)
    assert stale.status == "failed"

    # only QSMF_MAX_BACKTESTS run at once (run is still "active": the fake thread never finished it)
    with pytest.raises(quant.BacktestsBusy):
        quant.submit(session, {**req, "top_n": 7})
    quant._active.clear()
