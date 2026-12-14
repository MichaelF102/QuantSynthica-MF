"""Self-ping: a secondary keep-warm loop that calls the API's own public /api/v1/ping while the process is running.

It cannot wake a sleeping service: when Render idles the free instance the process stops and this loop with it. The real
anti-sleep mechanism is an external uptime monitor (see docs/deployment.md, "Keeping the API warm").
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os

import httpx

from app.core.config import get_settings

log = logging.getLogger("qsmf.keepalive")
PING_PATH = "/api/v1/ping"
MIN_INTERVAL_S = 60


def ping_url() -> str | None:
    """QSMF_SERVER_URL, else Render's RENDER_EXTERNAL_URL (set by Render itself); None when neither is set or the loop is off."""
    s = get_settings()
    if not s.keep_alive:
        return None
    base = (s.server_url or os.environ.get("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    return f"{base}{PING_PATH}" if base else None


async def _loop(url: str, interval: float) -> None:
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            await asyncio.sleep(interval)
            try:
                r = await client.get(url)
                if r.status_code != 204:
                    log.warning("keep-alive ping to %s answered %s", url, r.status_code)
            except Exception as exc:  # noqa: BLE001 - any failure is logged and the loop carries on
                log.warning("keep-alive ping to %s failed: %s", url, exc)


def start() -> asyncio.Task | None:
    """Start the loop on the running event loop; returns the task, or None when it is not configured."""
    url = ping_url()
    if url is None:
        return None
    interval = max(MIN_INTERVAL_S, get_settings().keep_alive_interval_s)
    log.info("keep-alive: pinging %s every %ss", url, interval)
    return asyncio.create_task(_loop(url, interval), name="keep-alive")


async def stop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
