"""Strict request validation producing exact Night Watch 400 error codes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.core.constants import (
    ANALYST_VERDICTS,
    CARD_ENTRY_MODES,
    CUSTOMER_AGE_BANDS,
    CUSTOMER_SEGMENTS,
    EVENT_TYPES,
    FRAUD_REASONS,
    RULE_DECISIONS,
    TRANSFER_RAILS,
)
from app.core.exceptions import (
    InvalidFieldError,
    MissingFieldError,
    UnknownTypeError,
)
from app.models.events import (
    AccountConfigItem,
    BeneficiaryBlock,
    CounterpartyBlock,
    CustomerBlock,
    MerchantBlock,
    SessionConfig,
    ValidatedEvent,
)
from app.models.rules import RawRuleModel, RawRulesetModel, RuleDefaultModel
from app.utils.serialization import canonical_json
from app.utils.timestamp import parse_date_yyyy_mm_dd, parse_dhaka_timestamp


def _require_present(obj: dict[str, Any], field: str) -> Any:
    if field not in obj or obj[field] is None:
        raise MissingFieldError(f"Missing or null field: {field}")
    return obj[field]


def _require_str(obj: dict[str, Any], field: str, *, non_empty: bool = False) -> str:
    val = _require_present(obj, field)
    if type(val) is not str:
        raise InvalidFieldError(f"Field {field} must be a string")
    if non_empty and len(val) == 0:
        raise InvalidFieldError(f"Field {field} must not be empty")
    return val


def _require_int(obj: dict[str, Any], field: str, *, min_val: int | None = None) -> int:
    val = _require_present(obj, field)
    if type(val) is not int:
        raise InvalidFieldError(f"Field {field} must be an integer")
    if min_val is not None and val < min_val:
        raise InvalidFieldError(f"Field {field} must be >= {min_val}")
    return val


def _require_bool(obj: dict[str, Any], field: str) -> bool:
    val = _require_present(obj, field)
    if type(val) is not bool:
        raise InvalidFieldError(f"Field {field} must be a boolean")
    return val


def _require_enum(obj: dict[str, Any], field: str, allowed: frozenset[str]) -> str:
    val = _require_str(obj, field)
    if val not in allowed:
        raise InvalidFieldError(f"Field {field} has invalid value {val!r}")
    return val


def _require_dict(obj: dict[str, Any], field: str) -> dict[str, Any]:
    val = _require_present(obj, field)
    if not isinstance(val, dict):
        raise InvalidFieldError(f"Field {field} must be an object")
    return val


def _require_list(obj: dict[str, Any], field: str) -> list[Any]:
    val = _require_present(obj, field)
    if not isinstance(val, list):
        raise InvalidFieldError(f"Field {field} must be an array")
    return val


def _parse_ts(obj: dict[str, Any], field: str) -> datetime:
    raw = _require_str(obj, field)
    try:
        return parse_dhaka_timestamp(raw)
    except ValueError as exc:
        raise InvalidFieldError(str(exc)) from exc


def _validate_customer(obj: dict[str, Any]) -> CustomerBlock:
    cust = _require_dict(obj, "customer")
    cid = _require_str(cust, "id", non_empty=True)
    segment = _require_enum(cust, "segment", CUSTOMER_SEGMENTS)
    age_band = _require_enum(cust, "age_band", CUSTOMER_AGE_BANDS)
    account_age_days = _require_int(cust, "account_age_days", min_val=0)
    last_active_days = _require_int(cust, "last_active_days", min_val=0)
    avg_monthly_out = _require_int(cust, "avg_monthly_out", min_val=0)
    home_geo = _require_str(cust, "home_geo", non_empty=True)
    return CustomerBlock(
        id=cid,
        segment=segment,
        age_band=age_band,
        account_age_days=account_age_days,
        last_active_days=last_active_days,
        avg_monthly_out=avg_monthly_out,
        home_geo=home_geo,
    )


def _validate_counterparty(obj: dict[str, Any]) -> CounterpartyBlock:
    cp = _require_dict(obj, "counterparty")
    account_id = _require_str(cp, "account_id", non_empty=True)
    bank = _require_str(cp, "bank")
    name = _require_str(cp, "name")
    if "first_seen" not in cp:
        raise MissingFieldError("Missing field: counterparty.first_seen")
    raw_fs = cp["first_seen"]
    parsed_fs: date | None = None
    if raw_fs is not None:
        if type(raw_fs) is not str:
            raise InvalidFieldError("counterparty.first_seen must be YYYY-MM-DD or null")
        try:
            parsed_fs = parse_date_yyyy_mm_dd(raw_fs)
        except ValueError as exc:
            raise InvalidFieldError(str(exc)) from exc
    return CounterpartyBlock(
        account_id=account_id,
        bank=bank,
        name=name,
        first_seen=parsed_fs,
    )


def _validate_beneficiary(obj: dict[str, Any]) -> BeneficiaryBlock:
    ben = _require_dict(obj, "beneficiary")
    return BeneficiaryBlock(
        account_id=_require_str(ben, "account_id", non_empty=True),
        bank=_require_str(ben, "bank"),
        name=_require_str(ben, "name"),
    )


def _validate_merchant(obj: dict[str, Any]) -> MerchantBlock:
    merch = _require_dict(obj, "merchant")
    return MerchantBlock(
        id=_require_str(merch, "id", non_empty=True),
        category=_require_str(merch, "category"),
        country=_require_str(merch, "country"),
    )


def _validate_ruleset(raw_rules: dict[str, Any]) -> RawRulesetModel:
    version = _require_str(raw_rules, "version", non_empty=True)
    raw_default = _require_dict(raw_rules, "default")
    default_decision = _require_enum(raw_default, "decision", RULE_DECISIONS)
    default_reason = _require_enum(raw_default, "reason", FRAUD_REASONS)
    raw_list = _require_list(raw_rules, "rules")
    parsed_rules: list[RawRuleModel] = []
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise InvalidFieldError(f"rules[{idx}] must be an object")
        rid = _require_str(item, "id", non_empty=True)
        priority = _require_int(item, "priority")
        enabled = _require_bool(item, "enabled")
        text = _require_str(item, "text")
        parsed_rules.append(RawRuleModel(id=rid, priority=priority, enabled=enabled, text=text))
    return RawRulesetModel(
        version=version,
        default=RuleDefaultModel(decision=default_decision, reason=default_reason),
        rules=parsed_rules,
    )


def _validate_config(obj: dict[str, Any]) -> SessionConfig:
    cfg = _require_dict(obj, "config")
    night_start = _parse_ts(cfg, "night_start")
    night_end = _parse_ts(cfg, "night_end")
    hold_capacity = _require_int(cfg, "hold_capacity_per_hour", min_val=0)
    gap_timeout = _require_int(cfg, "gap_timeout_ms", min_val=0)
    raw_accounts = _require_list(cfg, "accounts")
    accounts: list[AccountConfigItem] = []
    for idx, acc in enumerate(raw_accounts):
        if not isinstance(acc, dict):
            raise InvalidFieldError(f"config.accounts[{idx}] must be an object")
        acc_id = _require_str(acc, "account_id", non_empty=True)
        cust_id = _require_str(acc, "customer_id", non_empty=True)
        bal = _require_int(acc, "balance", min_val=0)
        accounts.append(AccountConfigItem(account_id=acc_id, customer_id=cust_id, balance=bal))
    raw_rules = _require_dict(cfg, "rules")
    ruleset = _validate_ruleset(raw_rules)
    return SessionConfig(
        night_start=night_start,
        night_end=night_end,
        hold_capacity_per_hour=hold_capacity,
        gap_timeout_ms=gap_timeout,
        accounts=accounts,
        rules=ruleset,
    )


def _optional_memo(obj: dict[str, Any]) -> str | None:
    if "memo" not in obj or obj["memo"] is None:
        return None
    val = obj["memo"]
    if type(val) is not str:
        raise InvalidFieldError("Field memo must be a string or null")
    return val


def validate_event_payload(raw_dict: dict[str, Any]) -> ValidatedEvent:
    """Validate raw JSON dictionary into a ValidatedEvent or raise 400 error."""
    session_id = _require_str(raw_dict, "session_id", non_empty=True)
    seq = _require_int(raw_dict, "seq", min_val=1)
    event_type = _require_str(raw_dict, "type")
    if event_type not in EVENT_TYPES:
        raise UnknownTypeError(f"Unknown event type: {event_type!r}")
    ts = _parse_ts(raw_dict, "ts")
    received_at = _parse_ts(raw_dict, "received_at")

    kwargs: dict[str, Any] = {
        "session_id": session_id,
        "seq": seq,
        "type": event_type,
        "ts": ts,
        "received_at": received_at,
        "raw_dict": raw_dict,
        "canonical_payload": canonical_json(raw_dict),
    }

    if event_type == "SESSION_START":
        if seq != 1:
            raise InvalidFieldError("SESSION_START must have seq == 1")
        kwargs["config"] = _validate_config(raw_dict)
    elif event_type == "SESSION_END":
        pass
    elif event_type == "RULES_UPDATE":
        kwargs["rules"] = _validate_ruleset(_require_dict(raw_dict, "rules"))
    elif event_type == "ANALYST_VERDICT":
        kwargs["ref_seq"] = _require_int(raw_dict, "ref_seq", min_val=1)
        kwargs["verdict"] = _require_enum(raw_dict, "verdict", ANALYST_VERDICTS)
    elif event_type == "BENEFICIARY_ADD":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["beneficiary"] = _validate_beneficiary(raw_dict)
    elif event_type == "BILL_PAY":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["account_id"] = _require_str(raw_dict, "account_id", non_empty=True)
        kwargs["amount"] = _require_int(raw_dict, "amount", min_val=1)
        kwargs["biller_category"] = _require_str(raw_dict, "biller_category", non_empty=True)
    elif event_type == "CARD_TXN":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["account_id"] = _require_str(raw_dict, "account_id", non_empty=True)
        kwargs["amount"] = _require_int(raw_dict, "amount", min_val=1)
        kwargs["card_id"] = _require_str(raw_dict, "card_id", non_empty=True)
        kwargs["merchant"] = _validate_merchant(raw_dict)
        kwargs["entry_mode"] = _require_enum(raw_dict, "entry_mode", CARD_ENTRY_MODES)
    elif event_type == "DEVICE_CHANGE":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["old_device_id"] = _require_str(raw_dict, "old_device_id", non_empty=True)
        kwargs["new_device_id"] = _require_str(raw_dict, "new_device_id", non_empty=True)
    elif event_type == "LOGIN":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["device_id"] = _require_str(raw_dict, "device_id", non_empty=True)
        kwargs["geo"] = _require_str(raw_dict, "geo", non_empty=True)
        kwargs["success"] = _require_bool(raw_dict, "success")
    elif event_type == "MFS_CASHOUT":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["account_id"] = _require_str(raw_dict, "account_id", non_empty=True)
        kwargs["amount"] = _require_int(raw_dict, "amount", min_val=1)
        kwargs["agent_id"] = _require_str(raw_dict, "agent_id", non_empty=True)
        kwargs["geo"] = _require_str(raw_dict, "geo", non_empty=True)
        kwargs["memo"] = _optional_memo(raw_dict)
    elif event_type == "PASSWORD_RESET":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["device_id"] = _require_str(raw_dict, "device_id", non_empty=True)
        kwargs["method"] = _require_str(raw_dict, "method", non_empty=True)
    elif event_type == "REMITTANCE_IN":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["account_id"] = _require_str(raw_dict, "account_id", non_empty=True)
        kwargs["amount"] = _require_int(raw_dict, "amount", min_val=1)
        kwargs["source_country"] = _require_str(raw_dict, "source_country", non_empty=True)
    elif event_type == "SALARY_CREDIT":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["account_id"] = _require_str(raw_dict, "account_id", non_empty=True)
        kwargs["amount"] = _require_int(raw_dict, "amount", min_val=1)
        kwargs["source"] = _require_str(raw_dict, "source", non_empty=True)
    elif event_type == "SIM_SWAP":
        kwargs["customer"] = _validate_customer(raw_dict)
    elif event_type == "TRANSFER":
        kwargs["customer"] = _validate_customer(raw_dict)
        kwargs["account_id"] = _require_str(raw_dict, "account_id", non_empty=True)
        kwargs["amount"] = _require_int(raw_dict, "amount", min_val=1)
        kwargs["rail"] = _require_enum(raw_dict, "rail", TRANSFER_RAILS)
        kwargs["device_id"] = _require_str(raw_dict, "device_id", non_empty=True)
        kwargs["geo"] = _require_str(raw_dict, "geo", non_empty=True)
        kwargs["counterparty"] = _validate_counterparty(raw_dict)
        kwargs["memo"] = _optional_memo(raw_dict)

    return ValidatedEvent(**kwargs)
