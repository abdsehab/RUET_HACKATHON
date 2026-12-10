"""Session state data models."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.models.events import SessionConfig, ValidatedEvent
from app.models.rules import CompiledRuleset


@dataclass
class AccountState:
    account_id: str
    customer_id: str
    opening_balance: int
    available_balance: int
    frozen: bool = False


@dataclass
class HoldRecord:
    seq: int
    account_id: str
    customer_id: str
    amount: int
    event_type: str
    receiver_account_id: str | None = None
    resolved: bool = False
    resolution: str | None = None  # "FRAUD" or "LEGIT"


@dataclass
class StoredResponse:
    seq: int
    canonical_payload: str
    status_code: int
    body: dict[str, Any]
    decision: str | None = None
    event: ValidatedEvent | None = None


@dataclass
class PendingEvent:
    seq: int
    event: ValidatedEvent
    arrived_at: float
    future: asyncio.Future[tuple[int, dict[str, Any]]]


@dataclass
class HistoryEntry:
    seq: int
    type: str
    ts: datetime
    ts_epoch: int
    raw: dict[str, Any]
    account_id: str | None
    customer_id: str | None
    device_id: str | None
    card_id: str | None
    counterparty_account_id: str | None
    amount: int | None
    memo: str | None
    agent_id: str | None
    success: bool | None
    method: str | None
    new_device_id: str | None
    counterparty_first_seen: Any


@dataclass
class SessionState:
    session_id: str
    config: SessionConfig
    accounts: dict[str, AccountState]
    customer_to_account: dict[str, str]
    active_ruleset: CompiledRuleset | None = None
    ended: bool = False

    # Sequencing & idempotency
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_seq: int = 1
    pending: dict[int, PendingEvent] = field(default_factory=dict)
    responses: dict[int, StoredResponse] = field(default_factory=dict)
    skipped_seqs: set[int] = field(default_factory=set)
    gap_timer_task: asyncio.Task[None] | None = None

    # Ledger, holds, freezes, fraud state
    holds: dict[int, HoldRecord] = field(default_factory=dict)
    hold_capacity_used: dict[tuple[date, int], int] = field(default_factory=dict)
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    beneficiary_add_ts: dict[tuple[str, str], datetime] = field(default_factory=dict)

    # Indexed history for fast O(1)/O(k) feature lookup
    history: list[HistoryEntry] = field(default_factory=list)
    by_account: dict[str, list[HistoryEntry]] = field(default_factory=dict)
    by_customer: dict[str, list[HistoryEntry]] = field(default_factory=dict)
    by_device: dict[str, list[HistoryEntry]] = field(default_factory=dict)
    by_card: dict[str, list[HistoryEntry]] = field(default_factory=dict)
    by_counterparty: dict[str, list[HistoryEntry]] = field(default_factory=dict)
