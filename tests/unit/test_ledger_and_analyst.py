"""Unit/service tests for banking ledger, holds, capacity, freezes, and analyst verdicts."""

from __future__ import annotations

import pytest

from tests.conftest import make_customer, make_session_start, ts_str


@pytest.mark.asyncio
async def test_ledger_internal_transfer_hold_verdict_and_freeze(client) -> None:
    rules = [
        {
            "id": "R-HOLD-10K",
            "priority": 10,
            "enabled": True,
            "text": (
                "If it's a transfer and the amount is at least 10000 Taka and the amount is less than 50000 Taka, "
                "hold it for the analysts as mule activity, and don't check any further rules."
            ),
        },
        {
            "id": "R-FREEZE-50K",
            "priority": 5,
            "enabled": True,
            "text": (
                "If the amount is 50000 Taka or more, decline it as an account takeover, "
                "freeze the account, and don't check any further rules."
            ),
        },
    ]
    start = make_session_start(
        session_id="S-LEDGER",
        accounts=[
            {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 20000},
        ],
        rules=rules,
        hold_capacity_per_hour=2,
    )
    r = await client.post("/decide", json=start)
    assert r.status_code == 200

    # seq 2: Approved INTERNAL transfer 5000 A-1 -> A-2 (A-1: 95000, A-2: 25000)
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "TRANSFER",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 5000,
            "rail": "INTERNAL",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "C2", "first_seen": None},
        },
    )
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 95000

    # seq 3: Held INTERNAL transfer 15000 A-1 -> A-2 (A-1: 80000 reserved, A-2 still 25000!)
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 3,
            "ts": ts_str(2),
            "received_at": ts_str(2),
            "type": "TRANSFER",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 15000,
            "rail": "INTERNAL",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "C2", "first_seen": None},
        },
    )
    assert r.json()["decision"] == "HOLD"
    assert r.json()["balance_after"] == 80000

    # seq 4: Held external transfer 12000 from A-1 (capacity 2/2 used in hour 22)
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 4,
            "ts": ts_str(3),
            "received_at": ts_str(3),
            "type": "TRANSFER",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 12000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "DBBL", "name": "Ext", "first_seen": None},
        },
    )
    assert r.json()["decision"] == "HOLD"
    assert r.json()["balance_after"] == 68000

    # seq 5: Next HOLD in same hour 22 exceeds capacity -> HOLD_CAPACITY_EXCEEDED -> APPROVE!
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 5,
            "ts": ts_str(4),
            "received_at": ts_str(4),
            "type": "TRANSFER",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 10000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-2", "bank": "DBBL", "name": "Ext2", "first_seen": None},
        },
    )
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert r.json()["matched_rules"] == ["R-HOLD-10K"]
    assert r.json()["balance_after"] == 58000

    # seq 6: Verdict LEGIT on seq 3 -> captures hold & credits A-2 (+15000 => 40000)!
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 6,
            "ts": ts_str(5),
            "received_at": ts_str(5),
            "type": "ANALYST_VERDICT",
            "ref_seq": 3,
            "verdict": "LEGIT",
        },
    )
    assert r.json()["decision"] == "ACK"

    # seq 7: Verdict FRAUD on seq 4 -> releases 12000 back to A-1 (58000 -> 70000) & marks X-1 fraud
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 7,
            "ts": ts_str(6),
            "received_at": ts_str(6),
            "type": "ANALYST_VERDICT",
            "ref_seq": 4,
            "verdict": "FRAUD",
        },
    )
    assert r.json()["decision"] == "ACK"

    # seq 8: Repeated verdict on seq 4 -> no extra money effect!
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 8,
            "ts": ts_str(7),
            "received_at": ts_str(7),
            "type": "ANALYST_VERDICT",
            "ref_seq": 4,
            "verdict": "FRAUD",
        },
    )
    assert r.json()["decision"] == "ACK"

    # seq 9: Bill pay on A-2 confirms A-2 has 40000 (20000 + 5000 + 15000)
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 9,
            "ts": ts_str(8),
            "received_at": ts_str(8),
            "type": "BILL_PAY",
            "customer": make_customer("C-2"),
            "account_id": "A-2",
            "amount": 1000,
            "biller_category": "GAS",
        },
    )
    assert r.json()["balance_after"] == 39000

    # seq 10: Insufficient funds on A-1 (has 70000, tries 80000)
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 10,
            "ts": ts_str(9),
            "received_at": ts_str(9),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 80000,
            "biller_category": "ELECTRICITY",
        },
    )
    assert r.json()["decision"] == "DECLINE"
    assert r.json()["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert r.json()["balance_after"] == 70000

    # seq 11: 50000 bill pay triggers freeze on A-1!
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 11,
            "ts": ts_str(10),
            "received_at": ts_str(10),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 50000,
            "biller_category": "ELECTRICITY",
        },
    )
    assert r.json()["decision"] == "DECLINE"
    assert r.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert r.json()["balance_after"] == 70000

    # seq 12: Money-out on frozen A-1 -> ACCOUNT_FROZEN
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 12,
            "ts": ts_str(11),
            "received_at": ts_str(11),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 100,
            "biller_category": "GAS",
        },
    )
    assert r.json()["decision"] == "DECLINE"
    assert r.json()["reason_codes"] == ["ACCOUNT_FROZEN"]

    # seq 13: SALARY_CREDIT into frozen A-1 still credits!
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 13,
            "ts": ts_str(12),
            "received_at": ts_str(12),
            "type": "SALARY_CREDIT",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 25000,
            "source": "Acme Corp",
        },
    )
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 95000

    # seq 14: REMITTANCE_IN into A-1 also credits!
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-LEDGER",
            "seq": 14,
            "ts": ts_str(13),
            "received_at": ts_str(13),
            "type": "REMITTANCE_IN",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 5000,
            "source_country": "UAE",
        },
    )
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 100000


@pytest.mark.asyncio
async def test_confirmed_fraud_payee_propagation_from_approved_transfer(client) -> None:
    rules = [
        {
            "id": "R-FRAUD-CP",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the bank's analysts have confirmed this payee as a fraudster, "
                "decline it as mule activity, and don't check any further rules."
            ),
        }
    ]
    await client.post("/decide", json=make_session_start("S-PROP", rules=rules))

    # seq 2: Transfer to X-MULE initially APPROVED
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-PROP",
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "TRANSFER",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 1000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-MULE", "bank": "EBL", "name": "Mule", "first_seen": None},
        },
    )
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["facts"] == {"counterparty.confirmed_fraud": False}

    # seq 3: Analyst marks seq 2 as FRAUD (no money effect on approved txn, but marks X-MULE!)
    await client.post(
        "/decide",
        json={
            "session_id": "S-PROP",
            "seq": 3,
            "ts": ts_str(2),
            "received_at": ts_str(2),
            "type": "ANALYST_VERDICT",
            "ref_seq": 2,
            "verdict": "FRAUD",
        },
    )

    # seq 4: C-2 transfers to X-MULE -> counterparty.confirmed_fraud is now True -> DECLINE!
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-PROP",
            "seq": 4,
            "ts": ts_str(3),
            "received_at": ts_str(3),
            "type": "TRANSFER",
            "customer": make_customer("C-2"),
            "account_id": "A-2",
            "amount": 1000,
            "rail": "NPSB",
            "device_id": "D-2",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-MULE", "bank": "EBL", "name": "Mule", "first_seen": None},
        },
    )
    assert r.json()["decision"] == "DECLINE"
    assert r.json()["reason_codes"] == ["MULE_ACTIVITY"]
    assert r.json()["facts"] == {"counterparty.confirmed_fraud": True}
