"""Health check endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from app.models.responses import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse, status_code=200)
async def health() -> HealthResponse:
    """Return service readiness status."""
    return HealthResponse(status="ok")
