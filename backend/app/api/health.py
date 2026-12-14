"""Liveness and health.

- /api/v1/ping: 204 with no body and no database access. For uptime monitors: it keeps the API warm without waking the hosted
  Postgres (Neon suspends an idle database and meters compute, so a monitor must not query it every few minutes).
- /api/v1/health: database check plus a status summary. JSON by default (Render's health check, the keepalive workflow, curl);
  a dark HTML page when a browser asks for text/html. Never calls an external service.
Neither has a rate limit (limits in app/core/limits.py are opt-in per route).
"""
import html
import time
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import __version__
from app.core.config import get_settings
from app.db import get_session
from app.models import NavCoverage
from app.services import analytics, quant

router = APIRouter(prefix="/api/v1", tags=["health"])
SERVICE = "QuantSynthica Mutual Funds API"
PAGE_TITLE = "QuantSynthica Mutual Funds Backend Health"
NO_STORE = {"Cache-Control": "no-store"}
STARTED = time.monotonic()
# The process's in-memory caches (functools.lru_cache). get_settings is deliberately not counted.
CACHES = (analytics._rf_cached, analytics._bench_cached, analytics._bench_members, quant._history_cached)


@router.api_route("/ping", methods=["GET", "HEAD"], status_code=204, response_class=Response)
def ping() -> Response:
    return Response(status_code=204, headers=NO_STORE)


def _uptime() -> tuple[int, dict[str, int]]:
    s = int(time.monotonic() - STARTED)
    return s, {"days": s // 86400, "hours": s % 86400 // 3600, "minutes": s % 3600 // 60, "seconds": s % 60}


def _cache() -> dict[str, Any]:
    infos = [c.cache_info() for c in CACHES]
    hits, misses = sum(i.hits for i in infos), sum(i.misses for i in infos)
    rate = hits / (hits + misses) * 100 if hits + misses else 0.0
    return {"entries": sum(i.currsize for i in infos), "hits": hits, "misses": misses, "hitRate": f"{rate:.2f}%"}


def status_payload(session: Session) -> dict[str, Any]:
    """One dict for both views, so the page and the JSON can never disagree."""
    s = get_settings()
    connected, as_of = True, None
    try:
        session.execute(text("select 1"))
        last = session.scalar(select(func.max(NavCoverage.last_date)))
        as_of = last.date().isoformat() if last else None
    except Exception:  # noqa: BLE001 - reported as unavailable, details are not leaked
        connected = False
    secs, parts = _uptime()
    return {
        "status": "ok" if connected else "error",
        "message": "Server is running" if connected else "Database unavailable",
        "service": SERVICE,
        "version": __version__,
        "environment": s.environment,
        "database": {"connected": connected, "status": "operational" if connected else "unavailable"},
        "nav_data": "present" if (s.data_dir / "silver" / "nav").is_dir() else "missing",
        "data_as_of": as_of,
        "assistant_model": "configured" if s.anthropic_api_key else "not configured",
        "backtests": "enabled" if s.enable_backtests else "disabled",
        "uptimeSeconds": secs,
        "uptime": parts,
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "cache": _cache(),
    }


def _wants_html(request: Request) -> bool:
    return request.query_params.get("format") != "json" and "text/html" in request.headers.get("accept", "").lower()


def render_page(p: dict[str, Any]) -> str:
    u = p["uptime"]
    ok = p["database"]["connected"]
    rows = [
        ("Status", p["status"]),
        ("Database", p["database"]["status"]),
        ("Uptime", f"{u['days']}d {u['hours']}h {u['minutes']}m {u['seconds']}s"),
        ("Uptime seconds", p["uptimeSeconds"]),
        ("Timestamp", p["timestamp"]),
        ("NAV data", p["nav_data"]),
        ("Data as of", p["data_as_of"] or "unknown"),
        ("Assistant model", p["assistant_model"]),
        ("Backtests", p["backtests"]),
        ("Environment", p["environment"]),
        ("Cached entries", p["cache"]["entries"]),
        ("Cache hits", p["cache"]["hits"]),
        ("Cache misses", p["cache"]["misses"]),
        ("Hit rate", p["cache"]["hitRate"]),
    ]
    body = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>" for k, v in rows)
    badge = '<p class="ok">&#9679; Operational</p>' if ok else '<p class="bad">&#9679; Degraded</p>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="robots" content="noindex">
<title>{PAGE_TITLE}</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin: 0; background: #0f172a; color: #e2e8f0; font-family: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; line-height: 1.5; }}
main {{ max-width: 720px; margin: 0 auto; padding: 48px 20px; }}
h1 {{ font-size: 1.5rem; font-weight: 600; margin: 0 0 6px; }}
.ok {{ color: #22c55e; font-weight: 600; margin: 0 0 24px; }}
.bad {{ color: #ef4444; font-weight: 600; margin: 0 0 24px; }}
table {{ width: 100%; border-collapse: collapse; background: #1e293b; border-radius: 12px; overflow: hidden; }}
th, td {{ text-align: left; padding: 10px 16px; border-bottom: 1px solid #334155; font-size: 0.95rem; }}
tr:last-child th, tr:last-child td {{ border-bottom: 0; }}
th {{ font-weight: 500; color: #94a3b8; width: 45%; }}
td {{ font-variant-numeric: tabular-nums; }}
footer {{ margin-top: 20px; font-size: 0.875rem; color: #94a3b8; }}
a {{ color: #93c5fd; }}
</style>
</head>
<body>
<main>
<h1>{PAGE_TITLE}</h1>
{badge}
<table>{body}</table>
<footer>Machine-readable response: <a href="/api/v1/health?format=json">JSON</a></footer>
</main>
</body>
</html>"""


@router.get("/health", response_model=None)
def health(request: Request, session: Annotated[Session, Depends(get_session)]) -> Response:
    p = status_payload(session)
    code = 200 if p["database"]["connected"] else 503
    if _wants_html(request):
        return HTMLResponse(render_page(p), status_code=code, headers=NO_STORE)
    if code != 200:  # unchanged contract for Render's health check and existing clients
        return JSONResponse({"detail": "database unavailable"}, status_code=503, headers=NO_STORE)
    return JSONResponse(p, headers=NO_STORE)
