"""Pydantic v2 models for incoming Night Watch events."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.rules import RawRulesetModel


class CustomerBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    segment: str
    age_band: str
    account_age_days: int
    last_active_days: int
    avg_monthly_out: int
    home_geo: str


class CounterpartyBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    account_id: str
    bank: str
    name: str
    first_seen: date | None


class BeneficiaryBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    account_id: str
    bank: str
    name: str


class MerchantBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    category: str
    country: str


class AccountConfigItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    account_id: str
    customer_id: str
    balance: int


class SessionConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    night_start: datetime
    night_end: datetime
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    accounts: list[AccountConfigItem]
    rules: RawRulesetModel


class ValidatedEvent(BaseModel):
    """Canonical validated event carrying parsed timestamps and raw payload."""

    model_config = ConfigDict(extra="ignore")

    session_id: str
    seq: int
    type: str
    ts: datetime
    received_at: datetime

    # Optional event-specific blocks / fields
    customer: CustomerBlock | None = None
    account_id: str | None = None
    amount: int | None = None
    rail: str | None = None
    device_id: str | None = None
    geo: str | None = None
    memo: str | None = None
    counterparty: CounterpartyBlock | None = None
    beneficiary: BeneficiaryBlock | None = None
    merchant: MerchantBlock | None = None
    agent_id: str | None = None
    card_id: str | None = None
    entry_mode: str | None = None
    biller_category: str | None = None
    source: str | None = None
    source_country: str | None = None
    success: bool | None = None
    old_device_id: str | None = None
    new_device_id: str | None = None
    method: str | None = None
    ref_seq: int | None = None
    verdict: str | None = None
    config: SessionConfig | None = None
    rules: RawRulesetModel | None = None

    raw_dict: dict[str, Any]
    canonical_payload: str
