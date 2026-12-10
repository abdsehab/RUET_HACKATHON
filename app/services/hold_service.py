"""Hold creation and Dhaka-hour analyst capacity management."""

from __future__ import annotations

from datetime import datetime

from app.models.events import ValidatedEvent
from app.models.session import HoldRecord, SessionState
from app.utils.timestamp import dhaka_hour_bucket


def has_hold_capacity(session: SessionState, event_ts: datetime) -> bool:
    """Return True if analysts have remaining capacity for the Dhaka hour of event_ts."""
    bucket = dhaka_hour_bucket(event_ts)
    used = session.hold_capacity_used.get(bucket, 0)
    return used < session.config.hold_capacity_per_hour


def consume_hold_capacity(session: SessionState, event_ts: datetime) -> None:
    """Consume one unit of analyst capacity for the Dhaka hour of event_ts."""
    bucket = dhaka_hour_bucket(event_ts)
    session.hold_capacity_used[bucket] = session.hold_capacity_used.get(bucket, 0) + 1


def create_hold(session: SessionState, event: ValidatedEvent) -> HoldRecord:
    """Create and register an open hold record for a held money-out event."""
    assert event.account_id is not None
    assert event.customer is not None
    assert event.amount is not None

    receiver_id: str | None = None
    if event.type == "TRANSFER" and event.rail == "INTERNAL" and event.counterparty is not None:
        receiver_id = event.counterparty.account_id

    record = HoldRecord(
        seq=event.seq,
        account_id=event.account_id,
        customer_id=event.customer.id,
        amount=event.amount,
        event_type=event.type,
        receiver_account_id=receiver_id,
    )
    session.holds[event.seq] = record
    return record
