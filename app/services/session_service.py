"""Isolated session registry and account validation."""

from __future__ import annotations

import asyncio
from typing import Any

from app.config import settings
from app.core.constants import MONEY_EVENT_TYPES
from app.core.exceptions import (
    InvalidFieldError,
    UnknownAccountError,
    UnknownSessionError,
)
from app.models.events import ValidatedEvent
from app.models.session import AccountState, SessionState
from app.services.sequence_manager import submit_event_to_session


class SessionManager:
    """Thread/async-safe registry managing isolated banking sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._registry_lock = asyncio.Lock()

    async def get_or_create_for_start(self, event: ValidatedEvent) -> SessionState:
        """Create a new isolated session on SESSION_START, or return existing on duplicate."""
        assert event.config is not None
        async with self._registry_lock:
            existing = self._sessions.get(event.session_id)
            if existing is not None:
                return existing

            accounts: dict[str, AccountState] = {}
            cust_to_acc: dict[str, str] = {}
            for acc_cfg in event.config.accounts:
                if acc_cfg.account_id in accounts:
                    raise InvalidFieldError(f"Duplicate account_id: {acc_cfg.account_id}")
                accounts[acc_cfg.account_id] = AccountState(
                    account_id=acc_cfg.account_id,
                    customer_id=acc_cfg.customer_id,
                    opening_balance=acc_cfg.balance,
                    available_balance=acc_cfg.balance,
                    frozen=False,
                )
                cust_to_acc[acc_cfg.customer_id] = acc_cfg.account_id

            session = SessionState(
                session_id=event.session_id,
                config=event.config,
                accounts=accounts,
                customer_to_account=cust_to_acc,
            )
            self._sessions[event.session_id] = session
            return session

    async def get_session(self, session_id: str) -> SessionState:
        """Return existing session or raise 400 UNKNOWN_SESSION."""
        async with self._registry_lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise UnknownSessionError(f"Unknown session_id: {session_id}")
        return session

    def validate_session_accounts(self, session: SessionState, event: ValidatedEvent) -> None:
        """Verify money event accounts exist in session config.accounts."""
        if event.type in MONEY_EVENT_TYPES:
            if event.account_id is None or event.account_id not in session.accounts:
                raise UnknownAccountError(f"Unknown account_id: {event.account_id}")
            if (
                event.type == "TRANSFER"
                and event.rail == "INTERNAL"
                and (
                    event.counterparty is None
                    or event.counterparty.account_id not in session.accounts
                )
            ):
                cp_acc = event.counterparty.account_id if event.counterparty else None
                raise UnknownAccountError(f"Unknown INTERNAL counterparty account: {cp_acc}")

    async def handle_event(self, event: ValidatedEvent) -> tuple[int, dict[str, Any]]:
        """Route a validated event to its isolated session and return (status, body)."""
        if event.type == "SESSION_START":
            session = await self.get_or_create_for_start(event)
        else:
            session = await self.get_session(event.session_id)
            self.validate_session_accounts(session, event)

        return await submit_event_to_session(
            session, event, request_timeout_s=settings.request_timeout_s
        )

    async def shutdown(self) -> None:
        """Cancel any pending gap timers cleanly on application shutdown."""
        async with self._registry_lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            async with session.lock:
                if session.gap_timer_task is not None and not session.gap_timer_task.done():
                    session.gap_timer_task.cancel()
                for entry in session.pending.values():
                    if not entry.future.done():
                        entry.future.cancel()
                session.pending.clear()
