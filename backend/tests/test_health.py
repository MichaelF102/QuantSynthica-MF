"""/api/v1/ping, /api/v1/health (JSON and HTML) and the self-ping loop."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db import get_session


def _app():
    from app.main import app

    return app


class _BrokenSession:
    def execute(self, *a, **k):
        raise RuntimeError("connection refused")

    def scalar(self, *a, **k):
        raise RuntimeError("connection refused")


@pytest.fixture()
def overrides():
    app = _app()
    yield app.dependency_overrides
    app.dependency_overrides.clear()


def test_ping_is_204_empty_uncached_and_never_opens_a_session(overrides):
    def no_db():
        raise AssertionError("ping must not touch the database")

    overrides[get_session] = no_db
    c = TestClient(_app())
    for r in (c.get("/api/v1/ping"), c.head("/api/v1/ping")):
        assert r.status_code == 204 and r.content == b"" and r.headers["cache-control"] == "no-store"


def test_health_json_by_default_and_for_any_accept(migrated):
    c = TestClient(_app())
    for headers in ({}, {"Accept": "*/*"}, {"Accept": "application/json"}):
        r = c.get("/api/v1/health", headers=headers)
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
        assert r.headers["cache-control"] == "no-store"
        b = r.json()
        assert b["status"] == "ok" and b["nav_data"] in ("present", "missing")  # the original contract
        assert b["database"] == {"connected": True, "status": "operational"}
        assert b["message"] == "Server is running" and b["service"] and b["version"]
        assert b["assistant_model"] in ("configured", "not configured") and b["backtests"] in ("enabled", "disabled")
        assert set(b["uptime"]) == {"days", "hours", "minutes", "seconds"} and b["uptimeSeconds"] >= 0
        assert b["timestamp"].endswith("Z") and len(b["timestamp"]) == 24
        assert set(b["cache"]) == {"entries", "hits", "misses", "hitRate"} and b["cache"]["hitRate"].endswith("%")


def test_health_html_for_browsers_and_json_when_asked(migrated):
    c = TestClient(_app())
    browser = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    r = c.get("/api/v1/health", headers={"Accept": browser})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html") and r.headers["cache-control"] == "no-store"
    page = r.text
    assert "<title>QuantSynthica Mutual Funds Backend Health</title>" in page
    assert "&#9679; Operational" in page and 'href="/api/v1/health?format=json"' in page
    for label in ("Status", "Database", "Uptime seconds", "NAV data", "Data as of", "Assistant model", "Hit rate"):
        assert f"<th>{label}</th>" in page
    j = c.get("/api/v1/health?format=json", headers={"Accept": browser})
    assert j.headers["content-type"].startswith("application/json") and j.json()["status"] == "ok"


def test_health_reports_a_broken_database_as_503_in_both_forms(overrides):
    overrides[get_session] = _BrokenSession
    c = TestClient(_app())
    r = c.get("/api/v1/health")
    assert r.status_code == 503 and r.json() == {"detail": "database unavailable"}
    h = c.get("/api/v1/health", headers={"Accept": "text/html"})
    assert h.status_code == 503 and "&#9679; Degraded" in h.text and "<td>unavailable</td>" in h.text
    assert "connection refused" not in h.text  # no internals leaked


def test_hit_rate_is_zero_without_lookups(monkeypatch):
    from app.api import health

    class Info:
        hits = misses = currsize = 0

    class Fake:
        @staticmethod
        def cache_info():
            return Info()

    monkeypatch.setattr(health, "CACHES", (Fake, Fake))
    assert health._cache() == {"entries": 0, "hits": 0, "misses": 0, "hitRate": "0.00%"}


def test_html_values_are_escaped():
    from app.api import health

    p = {"status": "ok", "database": {"connected": True, "status": "<script>x</script>"}, "uptime": {"days": 0, "hours": 0, "minutes": 0, "seconds": 1},
         "uptimeSeconds": 1, "timestamp": "t", "nav_data": "present", "data_as_of": None, "assistant_model": "not configured",
         "backtests": "enabled", "environment": "test", "cache": {"entries": 0, "hits": 0, "misses": 0, "hitRate": "0.00%"}}
    page = health.render_page(p)
    assert "<script>x</script>" not in page and "&lt;script&gt;" in page


def test_self_ping_needs_a_url_and_can_be_switched_off(monkeypatch):
    from app.core import keepalive

    monkeypatch.setenv("QSMF_KEEP_ALIVE", "true")
    monkeypatch.delenv("QSMF_SERVER_URL", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    get_settings.cache_clear()
    try:
        assert keepalive.ping_url() is None
        assert asyncio.run(_start_and_stop(keepalive)) is None  # no URL: no task

        monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://qsmf-api.onrender.com/")
        get_settings.cache_clear()
        assert keepalive.ping_url() == "https://qsmf-api.onrender.com/api/v1/ping"
        monkeypatch.setenv("QSMF_SERVER_URL", "https://api.example.com")
        get_settings.cache_clear()
        assert keepalive.ping_url() == "https://api.example.com/api/v1/ping"  # explicit setting wins
        assert asyncio.run(_start_and_stop(keepalive)) == "started"

        monkeypatch.setenv("QSMF_KEEP_ALIVE", "false")
        get_settings.cache_clear()
        assert keepalive.ping_url() is None
    finally:
        get_settings.cache_clear()


async def _start_and_stop(keepalive):
    task = keepalive.start()
    if task is None:
        return None
    await keepalive.stop(task)  # cancels cleanly, never raises
    assert task.cancelled()
    return "started"
