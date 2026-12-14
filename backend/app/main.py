import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import (
    account,
    admin,
    analytics,
    assistant,
    compare,
    coverage,
    funds,
    health,
    overview,
    portfolio,
    quant,
    reports,
    screener,
    stats,
)
from app.core import keepalive
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db import session_factory
from app.services import quant as quant_svc

settings = get_settings()
configure_logging(settings.log_level)
log = logging.getLogger("qsmf")

@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:  # never block startup on this: a database that is briefly down must not stop the API from coming up
        with session_factory()() as s:
            n = quant_svc.recover_interrupted(s)
        if n:
            log.warning("marked %d interrupted backtest(s) as failed", n)
    except Exception:
        log.exception("could not check for interrupted backtests")
    ping = keepalive.start()
    try:
        yield
    finally:
        await keepalive.stop(ping)


app = FastAPI(title="QuantSynthica Mutual Funds API", version=__version__, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_origin_regex=settings.cors_origin_regex, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"],
)
app.include_router(health.router)
app.include_router(funds.router)
app.include_router(overview.router)
app.include_router(screener.router)
app.include_router(compare.router)
app.include_router(coverage.router)
app.include_router(analytics.router)
app.include_router(quant.router)
app.include_router(portfolio.router)
app.include_router(reports.router)
app.include_router(account.router)
app.include_router(assistant.router)
app.include_router(admin.router)
app.include_router(stats.router)
