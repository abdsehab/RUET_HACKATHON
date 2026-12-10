"""Per-session event ordering, out-of-order buffering, and gap timeout manager."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.core.exceptions import PayloadMismatchError, StaleSeqError
from app.models.events import ValidatedEvent
from app.models.session import PendingEvent, SessionState
from app.services.event_processor import process_event_in_order
from app.services.idempotency_manager import check_processed_idempotency

logger = logging.getLogger(__name__)


def _drain_contiguous_ready(session: SessionState) -> None:
    """Process all contiguous pending events starting at session.next_seq.

    Must be called while holding session.lock.
    """
    while session.next_seq in session.pending:
        entry = session.pending.pop(session.next_seq)
        try:
            result = process_event_in_order(session, entry.event)
            if not entry.future.done():
                entry.future.set_result(result)
        except Exception as exc:  # pragma: no cover - defensive safeguard
            if not entry.future.done():
                entry.future.set_exception(exc)
        session.next_seq += 1


def _cancel_gap_timer(session: SessionState) -> None:
    """Cancel active gap timer if running. Must be called under session.lock."""
    if session.gap_timer_task is not None and not session.gap_timer_task.done():
        session.gap_timer_task.cancel()
    session.gap_timer_task = None


def _schedule_gap_timer(session: SessionState) -> None:
    """Schedule gap timer for earliest waiting pending event if a gap exists.

    Must be called under session.lock.
    """
    _cancel_gap_timer(session)
    if not session.pending:
        return

    earliest_arrived = min(entry.arrived_at for entry in session.pending.values())
    gap_s = session.config.gap_timeout_ms / 1000.0
    delay_s = max(0.0, (earliest_arrived + gap_s) - time.monotonic())

    async def _gap_timeout_worker() -> None:
        try:
            await asyncio.sleep(delay_s)
        except asyncio.CancelledError:
            return

        async with session.lock:
            now = time.monotonic()
            if not session.pending:
                session.gap_timer_task = None
                return

            # Give up missing sequences whose waiting window has elapsed
            while session.pending and session.next_seq not in session.pending:
                min_seq = min(session.pending.keys())
                earliest_for_gap = session.pending[min_seq].arrived_at
                if now + 0.002 >= earliest_for_gap + gap_s:
                    # Skip all missing sequences up to min_seq
                    while session.next_seq < min_seq:
                        logger.info(
                            "Skipping missing sequence after gap timeout",
                            extra={"session_id": session.session_id, "seq": session.next_seq},
                        )
                        session.skipped_seqs.add(session.next_seq)
                        session.next_seq += 1
                    _drain_contiguous_ready(session)
                else:
                    break

            session.gap_timer_task = None
            if session.pending:
                _schedule_gap_timer(session)

    session.gap_timer_task = asyncio.create_task(_gap_timeout_worker())


async def submit_event_to_session(
    session: SessionState, event: ValidatedEvent, request_timeout_s: float
) -> tuple[int, dict[str, Any]]:
    """Submit a validated event to its session sequencer and await its ordered result."""
    future_to_await: asyncio.Future[tuple[int, dict[str, Any]]] | None = None

    async with session.lock:
        seq = event.seq

        # 1. Check already-processed responses (idempotency / payload mismatch)
        cached = check_processed_idempotency(session, event)
        if cached is not None:
            return cached

        # 2. Check stale / skipped sequence
        if seq < session.next_seq or seq in session.skipped_seqs:
            raise StaleSeqError(
                f"Sequence {seq} arrived after session moved to seq {session.next_seq}"
            )

        # 3. Check duplicate currently buffered in pending
        if seq in session.pending:
            existing = session.pending[seq]
            if existing.event.canonical_payload != event.canonical_payload:
                raise PayloadMismatchError(f"Payload mismatch for buffered seq={seq}")
            future_to_await = existing.future
        else:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[tuple[int, dict[str, Any]]] = loop.create_future()
            session.pending[seq] = PendingEvent(
                seq=seq,
                event=event,
                arrived_at=time.monotonic(),
                future=fut,
            )
            future_to_await = fut

            # Process any contiguous events ready now
            _drain_contiguous_ready(session)

            # Recompute gap timer if future events remain buffered
            if session.pending:
                _schedule_gap_timer(session)
            else:
                _cancel_gap_timer(session)

    assert future_to_await is not None
    if future_to_await.done():
        return future_to_await.result()

    return await asyncio.wait_for(asyncio.shield(future_to_await), timeout=request_timeout_s)
