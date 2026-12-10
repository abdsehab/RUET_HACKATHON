"""Event decision endpoint."""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.exceptions import MalformedJsonError
from app.services.session_service import SessionManager
from app.validators.event_validator import validate_event_payload

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "/decide",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                    "example": {
                        "session_id": "S-TEST-01",
                        "seq": 1,
                        "type": "SESSION_START",
                        "ts": "2026-12-10T22:30:00+06:00",
                        "received_at": "2026-12-10T22:30:00+06:00",
                        "config": {
                            "night_start": "2026-12-10T22:30:00+06:00",
                            "night_end": "2026-12-11T04:00:00+06:00",
                            "hold_capacity_per_hour": 5,
                            "gap_timeout_ms": 1500,
                            "accounts": [
                                {
                                    "account_id": "A-TEST-01",
                                    "customer_id": "C-TEST-01",
                                    "balance": 80000,
                                }
                            ],
                            "rules": {
                                "version": "R-1",
                                "default": {
                                    "decision": "APPROVE",
                                    "reason": "NONE",
                                },
                                "rules": [],
                            },
                        },
                    },
                }
            },
        }
    },
)

async def decide(request: Request) -> JSONResponse:
    """Validate, sequence, and decide on a single Night Watch banking event."""
    raw_bytes = await request.body()
    try:
        decoded = raw_bytes.decode("utf-8")
        payload = json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MalformedJsonError("Request body is not valid JSON") from exc

    if not isinstance(payload, dict):
        raise MalformedJsonError("Request body must be a JSON object")

    event = validate_event_payload(payload)
    session_manager: SessionManager = request.app.state.session_manager

    status_code, body = await session_manager.handle_event(event)
    logger.info(
        "Event decided",
        extra={
            "session_id": event.session_id,
            "seq": event.seq,
            "event_type": event.type,
            "decision": body.get("decision"),
            "error_code": body.get("error"),
        },
    )
    return JSONResponse(status_code=status_code, content=body)
