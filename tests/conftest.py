"""Shared fixtures and event factory helpers for Night Watch tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest_asyncio

from app.main import app
from app.services.session_service import SessionManager
from app.utils.timestamp import DHAKA_TZ


def ts_str(offset_minutes: int = 0, base: str = "2026-12-10T22:00:00+06:00") -> str:
    """Return formatted Dhaka timestamp at base + offset_minutes."""
    dt = datetime.fromisoformat(base).astimezone(DHAKA_TZ) + timedelta(minutes=offset_minutes)
    return dt.isoformat(timespec="seconds")


def make_customer(
    cid: str = "C-1",
    segment: str = "SALARIED",
    age_band: str = "26-35",
    account_age_days: int = 400,
    last_active_days: int = 2,
    avg_monthly_out: int = 20000,
    home_geo: str = "Dhaka",
) -> dict[str, Any]:
    return {
        "id": cid,
        "segment": segment,
        "age_band": age_band,
        "account_age_days": account_age_days,
        "last_active_days": last_active_days,
        "avg_monthly_out": avg_monthly_out,
        "home_geo": home_geo,
    }


def make_session_start(
    session_id: str = "S-1",
    accounts: list[dict[str, Any]] | None = None,
    rules: list[dict[str, Any]] | None = None,
    default: dict[str, str] | None = None,
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = 150,
    ts: str = "2026-12-10T22:00:00+06:00",
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": 1,
        "ts": ts,
        "received_at": ts,
        "type": "SESSION_START",
        "config": {
            "night_start": ts,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": accounts
            or [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
            ],
            "rules": {
                "version": "R-1",
                "default": default or {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules or [],
            },
        },
    }


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """Async HTTPX client bound directly to FastAPI app with fresh SessionManager."""
    app.state.session_manager = SessionManager()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    await app.state.session_manager.shutdown()
