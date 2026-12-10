"""FastAPI application entrypoint for Night Watch."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.decide import router as decide_router
from app.api.health import router as health_router
from app.config import settings
from app.core.exceptions import NightWatchError
from app.core.logging import configure_logging
from app.services.session_service import SessionManager

configure_logging(settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage SessionManager lifecycle across application startup and shutdown."""
    session_manager = SessionManager()
    app.state.session_manager = session_manager
    logger.info("Night Watch API started")
    try:
        yield
    finally:
        await session_manager.shutdown()
        logger.info("Night Watch API stopped")


app = FastAPI(
    title="Night Watch — Byte City AI Hackathon",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

@app.exception_handler(NightWatchError)
async def night_watch_error_handler(
    request: Request, exc: NightWatchError
) -> JSONResponse:
    """Return exact official error contract {"error": "<CODE>"}."""
    return JSONResponse(status_code=exc.status_code, content={"error": exc.error_code})


@app.exception_handler(RequestValidationError)
async def request_validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Ensure FastAPI default 422 never leaks out of /decide."""
    return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Safeguard against unexpected internal errors without leaking internals."""
    logger.exception("Unhandled exception while processing request")
    return JSONResponse(status_code=500, content={"error": "INTERNAL_ERROR"})


app.include_router(health_router)
app.include_router(decide_router)
