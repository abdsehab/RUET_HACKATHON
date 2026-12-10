"""Analyst verdict processing: hold resolution and confirmed fraudulent payee propagation."""

from __future__ import annotations

from app.models.events import ValidatedEvent
from app.models.session import SessionState
from app.services.ledger_service import credit_account, release_hold_amount


def process_analyst_verdict(session: SessionState, event: ValidatedEvent) -> None:
    """Apply an ANALYST_VERDICT against an earlier event in the same session."""
    assert event.ref_seq is not None
    assert event.verdict is not None

    ref_seq = event.ref_seq
    verdict = event.verdict

    stored = session.responses.get(ref_seq)

    # Payee fraud propagation applies on any FRAUD verdict referencing an earlier TRANSFER,
    # regardless of whether that transfer was approved, held, or declined.
    if (
        verdict == "FRAUD"
        and stored is not None
        and stored.event is not None
        and stored.event.type == "TRANSFER"
        and stored.event.counterparty is not None
    ):
        session.confirmed_fraud_payees.add(stored.event.counterparty.account_id)

    # Financial hold settlement applies only if ref_seq is an open HOLD.
    hold = session.holds.get(ref_seq)
    if hold is None or hold.resolved:
        return

    hold.resolved = True
    hold.resolution = verdict

    if verdict == "FRAUD":
        release_hold_amount(session, hold.account_id, hold.amount)
    elif verdict == "LEGIT":
        # Reservation was already deducted from available balance on HOLD; capture is final,
        # and INTERNAL transfers now credit the receiving account.
        if hold.receiver_account_id is not None:
            credit_account(session, hold.receiver_account_id, hold.amount)
