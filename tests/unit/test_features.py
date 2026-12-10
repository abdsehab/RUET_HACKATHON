"""Dedicated unit tests covering all 8 built-in facts and all 49 historical features."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.constants import BUILTIN_FACT_KEYWORDS, FEATURE_KEYWORDS
from app.models.events import ValidatedEvent
from app.models.session import AccountState, SessionState
from app.services.feature_engine import (
    compute_facts_and_lookup,
    make_history_entry,
    record_history_entry,
)
from app.validators.event_validator import validate_event_payload
from tests.conftest import make_customer, make_session_start, ts_str


def _build_session() -> SessionState:
    start_raw = make_session_start(
        accounts=[
            {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 100000},
        ]
    )
    start_evt = validate_event_payload(start_raw)
    assert start_evt.config is not None
    return SessionState(
        session_id="S-1",
        config=start_evt.config,
        accounts={
            "A-1": AccountState("A-1", "C-1", 100000, 100000),
            "A-2": AccountState("A-2", "C-2", 100000, 100000),
        },
        customer_to_account={"C-1": "A-1", "C-2": "A-2"},
    )


def _ev(
    seq: int,
    etype: str,
    offset_m: int = 0,
    cid: str = "C-1",
    **extra: Any,
) -> ValidatedEvent:
    raw: dict[str, Any] = {
        "session_id": "S-1",
        "seq": seq,
        "type": etype,
        "ts": ts_str(offset_m),
        "received_at": ts_str(offset_m),
    }
    if etype not in ("SESSION_START", "SESSION_END", "RULES_UPDATE", "ANALYST_VERDICT"):
        raw["customer"] = make_customer(cid=cid)
    raw.update(extra)
    return validate_event_payload(raw)


def _add_hist(session: SessionState, ev: ValidatedEvent) -> None:
    record_history_entry(session, make_history_entry(ev))


def test_all_builtin_facts() -> None:
    session = _build_session()
    session.confirmed_fraud_payees.add("X-BAD")
    session.beneficiary_add_ts[("C-1", "X-BAD")] = datetime.fromisoformat(ts_str(10))

    transfer = _ev(
        2,
        "TRANSFER",
        offset_m=25,
        account_id="A-1",
        amount=5000,
        rail="NPSB",
        device_id="D-1",
        geo="Dhaka",
        counterparty={
            "account_id": "X-BAD",
            "bank": "DBBL",
            "name": "Bad Actor",
            "first_seen": "2026-12-07",
        },
        memo=None,
    )
    facts, lookup = compute_facts_and_lookup(
        session, transfer, make_history_entry(transfer), sorted(BUILTIN_FACT_KEYWORDS)
    )
    assert facts == {
        "account.balance": 100000,
        "counterparty.confirmed_fraud": True,
        "counterparty.first_seen_days": 3,
        "counterparty.is_new": False,
        "counterparty.mins_since_beneficiary_add": 15,
        "txn.amount_pct_of_monthly_avg": 25,
        "txn.geo_is_home": True,
        "txn.hour": 22,
    }
    assert lookup["event.memo"] is None

    # Card txn has no geo and is not a transfer
    card = _ev(
        3,
        "CARD_TXN",
        offset_m=30,
        account_id="A-1",
        amount=100,
        card_id="CARD-1",
        merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
        entry_mode="POS",
    )
    card_facts, _ = compute_facts_and_lookup(
        session, card, make_history_entry(card), sorted(BUILTIN_FACT_KEYWORDS)
    )
    assert card_facts["txn.geo_is_home"] is None
    assert card_facts["counterparty.is_new"] is None
    assert card_facts["counterparty.confirmed_fraud"] is None


def test_all_49_historical_features_exact_semantics() -> None:
    session = _build_session()

    # Build a rich chronological history across event types
    hist_events = [
        _ev(2, "LOGIN", 0, device_id="D-1", geo="Dhaka", success=False),
        _ev(3, "LOGIN", 5, device_id="D-2", geo="Dhaka", success=False),
        _ev(4, "LOGIN", 15, device_id="D-1", geo="Dhaka", success=True),
        _ev(5, "SIM_SWAP", 20),
        _ev(6, "DEVICE_CHANGE", 22, old_device_id="D-1", new_device_id="D-NEW"),
        _ev(7, "PASSWORD_RESET", 25, device_id="D-NEW", method="CALL_CENTER"),
        _ev(8, "BILL_PAY", 30, account_id="A-1", amount=1000, biller_category="ELECTRICITY"),
        _ev(
            9,
            "CARD_TXN",
            35,
            account_id="A-1",
            amount=50,
            card_id="CARD-1",
            merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
            entry_mode="ONLINE",
        ),
        _ev(
            10,
            "CARD_TXN",
            40,
            account_id="A-1",
            amount=2500,
            card_id="CARD-1",
            merchant={"id": "M-2", "category": "ELECTRONICS", "country": "BD"},
            entry_mode="POS",
        ),
        _ev(
            11,
            "MFS_CASHOUT",
            42,
            account_id="A-1",
            amount=12000,
            agent_id="AG-1",
            geo="Dhaka",
            memo="cashout1",
        ),
        _ev(
            12,
            "TRANSFER",
            44,
            account_id="A-1",
            amount=15000,
            rail="NPSB",
            device_id="D-1",
            geo="Dhaka",
            counterparty={"account_id": "X-99", "bank": "EBL", "name": "P1", "first_seen": None},
            memo="first memo",
        ),
        _ev(
            13,
            "TRANSFER",
            46,
            cid="C-2",
            account_id="A-2",
            amount=3000,
            rail="NPSB",
            device_id="D-1",
            geo="Dhaka",
            counterparty={"account_id": "X-99", "bank": "EBL", "name": "P1", "first_seen": "2026-12-01"},
            memo=None,
        ),
        # Latest transfer on A-1 has NO memo -> f.last_memo must be None!
        _ev(
            14,
            "TRANSFER",
            48,
            account_id="A-1",
            amount=4000,
            rail="NPSB",
            device_id="D-1",
            geo="Dhaka",
            counterparty={"account_id": "X-99", "bank": "EBL", "name": "P1", "first_seen": "2026-12-09"},
            memo=None,
        ),
    ]
    for e in hist_events:
        _add_hist(session, e)

    # Probe event at offset 50m: TRANSFER on A-1, D-1, X-99
    cur_transfer = _ev(
        15,
        "TRANSFER",
        50,
        account_id="A-1",
        amount=6000,
        rail="NPSB",
        device_id="D-1",
        geo="Dhaka",
        counterparty={"account_id": "X-99", "bank": "EBL", "name": "P1", "first_seen": None},
        memo="now",
    )
    t_facts, _ = compute_facts_and_lookup(
        session, cur_transfer, make_history_entry(cur_transfer), sorted(FEATURE_KEYWORDS)
    )

    assert len(FEATURE_KEYWORDS) == 49
    assert set(t_facts.keys()) == FEATURE_KEYWORDS

    # Check exact values on cur_transfer (t = 50m)
    assert t_facts["f.agents_90m"] == 1  # AG-1 from earlier MFS_CASHOUT; current is TRANSFER
    assert t_facts["f.bills_20m"] == 1  # seq 8 at 30m -> [30, 50] inclusive!
    assert t_facts["f.card_30m"] is None  # TRANSFER has no card_id!
    assert t_facts["f.card_cnt_5m"] is None
    assert t_facts["f.card_count_10m"] is None
    assert t_facts["f.card_max_120m"] is None
    assert t_facts["f.card_max_30m"] is None
    assert t_facts["f.card_txn_15m"] is None
    assert t_facts["f.small_card_10m"] is None
    assert t_facts["f.cash_count_60m"] == 1
    assert t_facts["f.cash_max_45m"] == 12000
    assert t_facts["f.cashouts_10m"] == 1  # seq 11 at 42m -> [40, 50]
    assert t_facts["f.cp_senders_30m"] == 2  # A-1 and A-2 (cur is also A-1)
    assert t_facts["f.cust_amt_60m"] == 15000 + 4000  # C-1 transfers (logins have no amount)
    assert t_facts["f.dev_big_60m"] == 1  # seq 12 (15000 on D-1); seq 11 was MFS_CASHOUT without device_id
    assert t_facts["f.dev_fail_30m"] == 0  # seq 2 was at 0m, outside [20, 50]
    assert t_facts["f.dev_people_60m"] == 2  # C-1 and C-2 on D-1
    assert t_facts["f.devices_60m"] == 2  # D-1 and D-2 in LOGINs of C-1
    assert t_facts["f.failed_25m"] == 0  # fails at 0m, 5m; window [25, 50]
    assert t_facts["f.failed_logins_20m"] == 0
    assert t_facts["f.failed_logins_30m"] == 0
    assert t_facts["f.failed_logins_45m"] == 1  # seq 3 at 5m in [5, 50] inclusive!
    assert t_facts["f.failed_logins_60m"] == 2  # seq 2 at 0m and seq 3 at 5m
    assert t_facts["f.last_memo"] is None  # seq 14 (latest transfer of A-1) has memo=None!
    assert t_facts["f.last_out_memo"] is None  # seq 14 is also latest transfer/cashout!
    assert t_facts["f.last_reset_method"] == "CALL_CENTER"
    assert t_facts["f.mins_since_device_change"] == 28
    assert t_facts["f.mins_since_fail"] == 45
    assert t_facts["f.mins_since_login"] == 35
    assert t_facts["f.mins_since_out"] == 2
    assert t_facts["f.mins_since_reset"] == 25
    assert t_facts["f.mins_since_sim_swap"] == 30
    assert t_facts["f.new_device"] == "D-NEW"
    assert t_facts["f.out_cnt_60m"] == 6  # seqs 8,9,10,11,12,14
    assert t_facts["f.out_count_10m"] == 4  # seqs 10(40),11(42),12(44),14(48) in [40,50]
    assert t_facts["f.out_count_15m"] == 5  # seqs 9(35),10(40),11(42),12(44),14(48)
    assert t_facts["f.out_count_20m"] == 6  # includes seq 8(30)
    assert t_facts["f.out_count_25m"] == 6
    assert t_facts["f.out_count_30m"] == 6
    assert t_facts["f.out_new_sum_90m"] == 15000  # seq 12 had first_seen=None
    assert t_facts["f.out_sum_30m_inc"] == 1000 + 50 + 2500 + 12000 + 15000 + 4000 + 6000
    assert t_facts["f.out_sum_15m"] == 50 + 2500 + 12000 + 15000 + 4000
    assert t_facts["f.out_sum_30m"] == 1000 + 50 + 2500 + 12000 + 15000 + 4000
    assert t_facts["f.out_sum_60m"] == 1000 + 50 + 2500 + 12000 + 15000 + 4000
    assert t_facts["f.out_sum_90m"] == 1000 + 50 + 2500 + 12000 + 15000 + 4000
    assert t_facts["f.payers_60m"] == 2
    assert t_facts["f.senders_15m"] == 2
    assert t_facts["f.senders_to_cp_60m"] == 2
    assert t_facts["f.tr_max_60m"] == 15000

    # Also test card-keyed features and inclusive card_max_120m on a CARD_TXN!
    cur_card = _ev(
        16,
        "CARD_TXN",
        45,
        account_id="A-1",
        amount=9999,
        card_id="CARD-1",
        merchant={"id": "M-3", "category": "TRAVEL", "country": "BD"},
        entry_mode="ONLINE",
    )
    c_facts, _ = compute_facts_and_lookup(
        session,
        cur_card,
        make_history_entry(cur_card),
        [
            "f.card_cnt_5m",
            "f.card_count_10m",
            "f.card_txn_15m",
            "f.card_30m",
            "f.card_max_30m",
            "f.card_max_120m",
            "f.small_card_10m",
        ],
    )
    # seq 9 at 35m (amt 50), seq 10 at 40m (amt 2500), cur at 45m (amt 9999)
    assert c_facts["f.card_cnt_5m"] == 1  # seq 10 at 40m in [40, 45]
    assert c_facts["f.card_count_10m"] == 2  # seq 9 at 35m and seq 10 at 40m in [35, 45]
    assert c_facts["f.card_txn_15m"] == 2
    assert c_facts["f.card_30m"] == 2
    assert c_facts["f.card_max_30m"] == 2500
    assert c_facts["f.card_max_120m"] == 9999  # current event counts!
    assert c_facts["f.small_card_10m"] == 1  # seq 9 had amount=50 <= 100

    # Also test empty-history defaults (e.g. max returns None, counts return 0)
    empty_session = _build_session()
    empty_card = _ev(
        2,
        "CARD_TXN",
        10,
        account_id="A-1",
        amount=500,
        card_id="CARD-NEW",
        merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
        entry_mode="POS",
    )
    e_facts, _ = compute_facts_and_lookup(
        empty_session,
        empty_card,
        make_history_entry(empty_card),
        ["f.card_max_30m", "f.cash_max_45m", "f.tr_max_60m", "f.card_cnt_5m", "f.agents_90m"],
    )
    assert e_facts == {
        "f.card_max_30m": None,
        "f.cash_max_45m": None,
        "f.tr_max_60m": None,
        "f.card_cnt_5m": 0,
        "f.agents_90m": 0,
    }
