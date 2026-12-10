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


@router.post("/decide")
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
