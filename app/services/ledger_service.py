"""Exact integer banking ledger and account freeze operations."""

from __future__ import annotations

from app.models.session import SessionState


def get_available_balance(session: SessionState, account_id: str) -> int:
    """Return available integer balance for an account."""
    return session.accounts[account_id].available_balance


def credit_account(session: SessionState, account_id: str, amount: int) -> int:
    """Credit positive integer amount to available balance."""
    acc = session.accounts[account_id]
    acc.available_balance += amount
    return acc.available_balance


def debit_account(session: SessionState, account_id: str, amount: int) -> int:
    """Debit approved amount from available balance."""
    acc = session.accounts[account_id]
    acc.available_balance -= amount
    return acc.available_balance


def reserve_hold_amount(session: SessionState, account_id: str, amount: int) -> int:
    """Reserve held amount, lowering available balance immediately."""
    acc = session.accounts[account_id]
    acc.available_balance -= amount
    return acc.available_balance


def release_hold_amount(session: SessionState, account_id: str, amount: int) -> int:
    """Release previously reserved hold amount back to available balance."""
    acc = session.accounts[account_id]
    acc.available_balance += amount
    return acc.available_balance


def is_account_frozen(session: SessionState, account_id: str) -> bool:
    """Return True iff the account is frozen for the remainder of the night."""
    return session.accounts[account_id].frozen


def freeze_account(session: SessionState, account_id: str) -> None:
    """Freeze the account for the remainder of the night."""
    session.accounts[account_id].frozen = True
