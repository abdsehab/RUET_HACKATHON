"""Fact and historical feature calculation engine per Rule Language §1.5, §1.6, §2."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.constants import (
    EVENT_FIELD_KEYWORDS,
    MONEY_OUT_TYPES,
    OUTGOING_PAYMENT_TYPES,
)
from app.models.events import ValidatedEvent
from app.models.session import HistoryEntry, SessionState
from app.utils.comparison import is_strict_int
from app.utils.timestamp import DHAKA_TZ, dhaka_hour, epoch_seconds, whole_minutes_between


def make_history_entry(event: ValidatedEvent) -> HistoryEntry:
    """Create an indexed HistoryEntry from a validated event."""
    return HistoryEntry(
        seq=event.seq,
        type=event.type,
        ts=event.ts,
        ts_epoch=epoch_seconds(event.ts),
        raw=event.raw_dict,
        account_id=event.account_id,
        customer_id=event.customer.id if event.customer else None,
        device_id=event.device_id,
        card_id=event.card_id,
        counterparty_account_id=event.counterparty.account_id if event.counterparty else None,
        amount=event.amount,
        memo=event.memo,
        agent_id=event.agent_id,
        success=event.success,
        method=event.method,
        new_device_id=event.new_device_id,
        counterparty_first_seen=(
            event.raw_dict.get("counterparty", {}).get("first_seen")
            if isinstance(event.raw_dict.get("counterparty"), dict)
            else None
        ),
    )


def record_history_entry(session: SessionState, entry: HistoryEntry) -> None:
    """Append a processed event into session history and all entity indexes."""
    session.history.append(entry)
    if entry.account_id is not None:
        session.by_account.setdefault(entry.account_id, []).append(entry)
    if entry.customer_id is not None:
        session.by_customer.setdefault(entry.customer_id, []).append(entry)
    if entry.device_id is not None:
        session.by_device.setdefault(entry.device_id, []).append(entry)
    if entry.card_id is not None:
        session.by_card.setdefault(entry.card_id, []).append(entry)
    if entry.counterparty_account_id is not None:
        session.by_counterparty.setdefault(entry.counterparty_account_id, []).append(entry)


def extract_event_fields(event: ValidatedEvent) -> dict[str, Any]:
    """Extract every keyword-table event.* field from the current event."""
    raw = event.raw_dict
    out: dict[str, Any] = {}
    for kw in EVENT_FIELD_KEYWORDS:
        parts = kw.split(".")[1:]
        cur: Any = raw
        for p in parts:
            if isinstance(cur, dict) and p in cur:
                cur = cur[p]
            else:
                cur = None
                break
        # Only JSON scalars or date strings (never dicts/lists) are valid leaf facts
        if isinstance(cur, (dict, list)):
            cur = None
        out[kw] = cur
    return out


def compute_builtin_fact(session: SessionState, event: ValidatedEvent, keyword: str) -> Any:
    """Compute one built-in fact for the current event."""
    is_money_out = event.type in MONEY_OUT_TYPES

    if keyword == "account.balance":
        if not is_money_out or event.account_id is None:
            return None
        acc = session.accounts.get(event.account_id)
        return acc.available_balance if acc is not None else None

    if keyword == "txn.hour":
        if not is_money_out:
            return None
        return dhaka_hour(event.ts)

    if keyword == "txn.geo_is_home":
        if not is_money_out or event.geo is None or event.customer is None:
            return None
        return event.geo == event.customer.home_geo

    if keyword == "txn.amount_pct_of_monthly_avg":
        if not is_money_out or event.amount is None or event.customer is None:
            return None
        denom = max(1, event.customer.avg_monthly_out)
        return (event.amount * 100) // denom

    if event.type != "TRANSFER":
        return None

    if keyword == "counterparty.is_new":
        if event.counterparty is None:
            return None
        return event.counterparty.first_seen is None

    if keyword == "counterparty.first_seen_days":
        if event.counterparty is None or event.counterparty.first_seen is None:
            return None
        event_date = event.ts.astimezone(DHAKA_TZ).date()
        return (event_date - event.counterparty.first_seen).days

    if keyword == "counterparty.confirmed_fraud":
        if event.counterparty is None:
            return None
        return event.counterparty.account_id in session.confirmed_fraud_payees

    if keyword == "counterparty.mins_since_beneficiary_add":
        if event.customer is None or event.counterparty is None:
            return None
        add_ts = session.beneficiary_add_ts.get((event.customer.id, event.counterparty.account_id))
        if add_ts is None:
            return None
        return whole_minutes_between(add_ts, event.ts)

    return None


# ---------------------------------------------------------------------------
# Declarative Feature Specifications (Rule Language §2)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _WindowSpec:
    key_kind: str  # account, customer, device, card, counterparty
    types: frozenset[str]
    window_mins: int
    include_current: bool
    agg: str  # count, sum_amount, max_amount, distinct
    empty_value: Any
    distinct_attr: str | None = None
    filter_fn: Callable[[HistoryEntry], bool] | None = None


@dataclass(frozen=True)
class _LatestSpec:
    key_kind: str
    types: frozenset[str]
    mode: str  # mins_since, attr
    attr_name: str | None = None
    filter_fn: Callable[[HistoryEntry], bool] | None = None


def _is_failed_login(e: HistoryEntry) -> bool:
    return e.success is False


def _is_success_login(e: HistoryEntry) -> bool:
    return e.success is True


def _is_big_amount(e: HistoryEntry) -> bool:
    return is_strict_int(e.amount) and e.amount >= 10000  # type: ignore[operator]


def _is_small_card(e: HistoryEntry) -> bool:
    return is_strict_int(e.amount) and e.amount <= 100  # type: ignore[operator]


def _is_new_cp_transfer(e: HistoryEntry) -> bool:
    return e.counterparty_first_seen is None


_WINDOW_FEATURES: dict[str, _WindowSpec] = {
    "f.agents_90m": _WindowSpec("account", frozenset({"MFS_CASHOUT"}), 90, True, "distinct", 0, "agent_id"),
    "f.bills_20m": _WindowSpec("account", frozenset({"BILL_PAY"}), 20, False, "count", 0),
    "f.card_30m": _WindowSpec("card", frozenset({"CARD_TXN"}), 30, False, "count", 0),
    "f.card_cnt_5m": _WindowSpec("card", frozenset({"CARD_TXN"}), 5, False, "count", 0),
    "f.card_count_10m": _WindowSpec("card", frozenset({"CARD_TXN"}), 10, False, "count", 0),
    "f.card_max_120m": _WindowSpec("card", frozenset({"CARD_TXN"}), 120, True, "max_amount", None),
    "f.card_max_30m": _WindowSpec("card", frozenset({"CARD_TXN"}), 30, False, "max_amount", None),
    "f.card_txn_15m": _WindowSpec("card", frozenset({"CARD_TXN"}), 15, False, "count", 0),
    "f.cash_count_60m": _WindowSpec("customer", frozenset({"MFS_CASHOUT"}), 60, False, "count", 0),
    "f.cash_max_45m": _WindowSpec("account", frozenset({"MFS_CASHOUT"}), 45, False, "max_amount", None),
    "f.cashouts_10m": _WindowSpec("account", frozenset({"MFS_CASHOUT"}), 10, False, "count", 0),
    "f.cp_senders_30m": _WindowSpec("counterparty", frozenset({"TRANSFER"}), 30, True, "distinct", 0, "account_id"),
    "f.cust_amt_60m": _WindowSpec("customer", frozenset({"TRANSFER", "LOGIN"}), 60, False, "sum_amount", 0),
    "f.dev_big_60m": _WindowSpec(
        "device", frozenset({"TRANSFER", "MFS_CASHOUT"}), 60, False, "count", 0, filter_fn=_is_big_amount
    ),
    "f.dev_fail_30m": _WindowSpec(
        "device", frozenset({"LOGIN"}), 30, False, "count", 0, filter_fn=_is_failed_login
    ),
    "f.dev_people_60m": _WindowSpec(
        "device", frozenset({"LOGIN", "TRANSFER"}), 60, False, "distinct", 0, "customer_id"
    ),
    "f.devices_60m": _WindowSpec("customer", frozenset({"LOGIN"}), 60, False, "distinct", 0, "device_id"),
    "f.failed_25m": _WindowSpec(
        "customer", frozenset({"LOGIN"}), 25, False, "count", 0, filter_fn=_is_failed_login
    ),
    "f.failed_logins_20m": _WindowSpec(
        "customer", frozenset({"LOGIN"}), 20, False, "count", 0, filter_fn=_is_failed_login
    ),
    "f.failed_logins_30m": _WindowSpec(
        "customer", frozenset({"LOGIN"}), 30, False, "count", 0, filter_fn=_is_failed_login
    ),
    "f.failed_logins_45m": _WindowSpec(
        "customer", frozenset({"LOGIN"}), 45, False, "count", 0, filter_fn=_is_failed_login
    ),
    "f.failed_logins_60m": _WindowSpec(
        "customer", frozenset({"LOGIN"}), 60, False, "count", 0, filter_fn=_is_failed_login
    ),
    "f.out_cnt_60m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 60, False, "count", 0),
    "f.out_count_10m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 10, False, "count", 0),
    "f.out_count_15m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 15, False, "count", 0),
    "f.out_count_20m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 20, False, "count", 0),
    "f.out_count_25m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 25, False, "count", 0),
    "f.out_count_30m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 30, False, "count", 0),
    "f.out_new_sum_90m": _WindowSpec(
        "account", frozenset({"TRANSFER"}), 90, False, "sum_amount", 0, filter_fn=_is_new_cp_transfer
    ),
    "f.out_sum_30m_inc": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 30, True, "sum_amount", 0),
    "f.out_sum_15m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 15, False, "sum_amount", 0),
    "f.out_sum_30m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 30, False, "sum_amount", 0),
    "f.out_sum_60m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 60, False, "sum_amount", 0),
    "f.out_sum_90m": _WindowSpec("account", OUTGOING_PAYMENT_TYPES, 90, False, "sum_amount", 0),
    "f.payers_60m": _WindowSpec("counterparty", frozenset({"TRANSFER"}), 60, False, "distinct", 0, "account_id"),
    "f.senders_15m": _WindowSpec("counterparty", frozenset({"TRANSFER"}), 15, True, "distinct", 0, "account_id"),
    "f.senders_to_cp_60m": _WindowSpec("counterparty", frozenset({"TRANSFER"}), 60, True, "distinct", 0, "account_id"),
    "f.small_card_10m": _WindowSpec(
        "card", frozenset({"CARD_TXN"}), 10, False, "count", 0, filter_fn=_is_small_card
    ),
    "f.tr_max_60m": _WindowSpec("account", frozenset({"TRANSFER"}), 60, False, "max_amount", None),
}

_LATEST_FEATURES: dict[str, _LatestSpec] = {
    "f.last_memo": _LatestSpec("account", frozenset({"TRANSFER"}), "attr", "memo"),
    "f.last_out_memo": _LatestSpec("account", frozenset({"TRANSFER", "MFS_CASHOUT"}), "attr", "memo"),
    "f.last_reset_method": _LatestSpec("customer", frozenset({"PASSWORD_RESET"}), "attr", "method"),
    "f.new_device": _LatestSpec("customer", frozenset({"DEVICE_CHANGE"}), "attr", "new_device_id"),
    "f.mins_since_device_change": _LatestSpec("customer", frozenset({"DEVICE_CHANGE"}), "mins_since"),
    "f.mins_since_fail": _LatestSpec("customer", frozenset({"LOGIN"}), "mins_since", filter_fn=_is_failed_login),
    "f.mins_since_login": _LatestSpec("customer", frozenset({"LOGIN"}), "mins_since", filter_fn=_is_success_login),
    "f.mins_since_out": _LatestSpec("account", OUTGOING_PAYMENT_TYPES, "mins_since"),
    "f.mins_since_reset": _LatestSpec("customer", frozenset({"PASSWORD_RESET"}), "mins_since"),
    "f.mins_since_sim_swap": _LatestSpec("customer", frozenset({"SIM_SWAP"}), "mins_since"),
}


def _get_key_and_index(
    session: SessionState, event: ValidatedEvent, key_kind: str
) -> tuple[str | None, list[HistoryEntry]]:
    if key_kind == "account":
        key = event.account_id
        return key, (session.by_account.get(key, []) if key is not None else [])
    if key_kind == "customer":
        key = event.customer.id if event.customer else None
        return key, (session.by_customer.get(key, []) if key is not None else [])
    if key_kind == "device":
        key = event.device_id
        return key, (session.by_device.get(key, []) if key is not None else [])
    if key_kind == "card":
        key = event.card_id
        return key, (session.by_card.get(key, []) if key is not None else [])
    if key_kind == "counterparty":
        key = event.counterparty.account_id if event.counterparty else None
        return key, (session.by_counterparty.get(key, []) if key is not None else [])
    return None, []


def compute_historical_feature(
    session: SessionState,
    event: ValidatedEvent,
    current_entry: HistoryEntry,
    keyword: str,
) -> Any:
    """Compute a single f.* historical feature for the current event."""
    if keyword in _WINDOW_FEATURES:
        spec = _WINDOW_FEATURES[keyword]
        key_val, entries = _get_key_and_index(session, event, spec.key_kind)
        if key_val is None:
            return None

        t_epoch = current_entry.ts_epoch
        win_start = t_epoch - spec.window_mins * 60

        qualifying: list[HistoryEntry] = []
        # Iterate backwards over chronological index; break once outside window
        for entry in reversed(entries):
            if entry.ts_epoch < win_start:
                break
            if entry.ts_epoch > t_epoch:
                continue
            if entry.type not in spec.types:
                continue
            if spec.filter_fn is not None and not spec.filter_fn(entry):
                continue
            qualifying.append(entry)

        if spec.include_current:
            if (
                current_entry.type in spec.types
                and (spec.filter_fn is None or spec.filter_fn(current_entry))
            ):
                qualifying.append(current_entry)

        if not qualifying:
            return spec.empty_value

        if spec.agg == "count":
            return len(qualifying)

        if spec.agg == "sum_amount":
            total = 0
            for e in qualifying:
                if is_strict_int(e.amount):
                    total += e.amount  # type: ignore[operator]
            return total

        if spec.agg == "max_amount":
            amounts: list[int] = [
                e.amount for e in qualifying if e.amount is not None and is_strict_int(e.amount)
            ]
            return max(amounts) if amounts else None

        if spec.agg == "distinct":
            assert spec.distinct_attr is not None
            seen: set[tuple[type[Any], Any]] = set()
            for e in qualifying:
                val = getattr(e, spec.distinct_attr)
                if val is not None:
                    seen.add((type(val), val))
            return len(seen)

        return spec.empty_value

    if keyword in _LATEST_FEATURES:
        lspec = _LATEST_FEATURES[keyword]
        key_val, entries = _get_key_and_index(session, event, lspec.key_kind)
        if key_val is None:
            return None

        for entry in reversed(entries):
            if entry.type not in lspec.types:
                continue
            if lspec.filter_fn is not None and not lspec.filter_fn(entry):
                continue
            if lspec.mode == "mins_since":
                return whole_minutes_between(entry.ts, event.ts)
            if lspec.mode == "attr":
                assert lspec.attr_name is not None
                return getattr(entry, lspec.attr_name)
        return None

    return None


def compute_facts_and_lookup(
    session: SessionState,
    event: ValidatedEvent,
    current_entry: HistoryEntry,
    graded_fact_names: list[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute both:
    - response_facts: exact dict of graded facts (built-in + f.*) read by enabled rules
    - rule_lookup: full dict including event.* fields and graded facts for rule evaluation
    """
    rule_lookup = extract_event_fields(event)
    response_facts: dict[str, Any] = {}

    for name in graded_fact_names:
        if name.startswith("f."):
            val = compute_historical_feature(session, event, current_entry, name)
        else:
            val = compute_builtin_fact(session, event, name)
        response_facts[name] = val
        rule_lookup[name] = val

    return response_facts, rule_lookup
