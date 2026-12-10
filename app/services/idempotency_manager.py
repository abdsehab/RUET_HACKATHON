"""Strict idempotency checking and response caching."""

from __future__ import annotations

from typing import Any

from app.core.exceptions import PayloadMismatchError
from app.models.events import ValidatedEvent
from app.models.session import SessionState, StoredResponse


def check_processed_idempotency(
    session: SessionState, event: ValidatedEvent
) -> tuple[int, dict[str, Any]] | None:
    """Return cached (status, body) if seq was already processed with identical payload.

    Raises PayloadMismatchError (409) if seq exists with a different payload.
    Returns None if seq has not been processed yet.
    """
    stored = session.responses.get(event.seq)
    if stored is None:
        return None
    if stored.canonical_payload != event.canonical_payload:
        raise PayloadMismatchError(f"Payload mismatch for seq={event.seq}")
    return (stored.status_code, stored.body)


def store_response(
    session: SessionState,
    event: ValidatedEvent,
    status_code: int,
    body: dict[str, Any],
    decision: str | None = None,
) -> None:
    """Persist response for future idempotent replay."""
    session.responses[event.seq] = StoredResponse(
        seq=event.seq,
        canonical_payload=event.canonical_payload,
        status_code=status_code,
        body=body,
        decision=decision,
        event=event,
    )
