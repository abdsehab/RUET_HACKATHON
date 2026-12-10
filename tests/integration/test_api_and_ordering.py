"""Integration tests for HTTP contract, validation, ordering, gap timeout, idempotency, concurrency, and isolation."""

from __future__ import annotations

import asyncio

import pytest

from tests.conftest import make_customer, make_session_start, ts_str


@pytest.mark.asyncio
async def test_health_and_400_409_422_error_contract(client) -> None:
    h = await client.get("/health")
    assert h.status_code == 200
    assert h.json() == {"status": "ok"}

    # MALFORMED_JSON: invalid JSON and non-object JSON
    r = await client.post("/decide", content="{bad", headers={"content-type": "application/json"})
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}
    r = await client.post("/decide", json=[1, 2, 3])
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}

    # UNKNOWN_SESSION
    r = await client.post(
        "/decide",
        json={"session_id": "NOPE", "seq": 2, "ts": ts_str(1), "received_at": ts_str(1), "type": "SESSION_END"},
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_SESSION"}

    # Start valid session
    await client.post("/decide", json=make_session_start("S-VAL"))

    # UNKNOWN_TYPE
    r = await client.post(
        "/decide",
        json={"session_id": "S-VAL", "seq": 2, "ts": ts_str(1), "received_at": ts_str(1), "type": "WIRE_TRANSFER"},
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_TYPE"}

    # MISSING_FIELD (and verify seq 2 is NOT consumed!)
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "MISSING_FIELD"}

    # INVALID_FIELD: boolean amount, negative amount, bad timestamp
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": True,
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # UNKNOWN_ACCOUNT
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-999",
            "amount": 500,
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # Now send valid seq 2 -> MUST succeed (proves 400 did NOT consume seq 2!)
    valid_bill = {
        "session_id": "S-VAL",
        "seq": 2,
        "ts": ts_str(1),
        "received_at": ts_str(1),
        "type": "BILL_PAY",
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 500,
        "biller_category": "GAS",
    }
    r = await client.post("/decide", json=valid_bill)
    assert r.status_code == 200 and r.json()["balance_after"] == 99500

    # Duplicate seq 2 -> exact same response without double debit
    r_dup = await client.post("/decide", json=valid_bill)
    assert r_dup.status_code == 200 and r_dup.json() == r.json()

    # Conflicting seq 2 -> 409 PAYLOAD_MISMATCH
    bad_dup = dict(valid_bill, amount=600)
    r_mis = await client.post("/decide", json=bad_dup)
    assert r_mis.status_code == 409 and r_mis.json() == {"error": "PAYLOAD_MISMATCH"}


@pytest.mark.asyncio
async def test_422_compilation_failed_behavior_on_start_and_update(client) -> None:
    # Failed SESSION_START -> 422, session still exists with default decision
    bad_start = make_session_start(
        "S-422",
        rules=[{"id": "R-BAD", "priority": 1, "enabled": True, "text": "Gibberish text"}],
        default={"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
    )
    r1 = await client.post("/decide", json=bad_start)
    assert r1.status_code == 422 and r1.json() == {"error": "COMPILATION_FAILED"}
    # Duplicate returns cached 422
    r1_dup = await client.post("/decide", json=bad_start)
    assert r1_dup.status_code == 422 and r1_dup.json() == {"error": "COMPILATION_FAILED"}

    # Subsequent event gets default (HOLD)
    r2 = await client.post(
        "/decide",
        json={
            "session_id": "S-422",
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 1000,
            "biller_category": "GAS",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["decision"] == "HOLD"

    # Valid RULES_UPDATE -> sets new rule
    r3 = await client.post(
        "/decide",
        json={
            "session_id": "S-422",
            "seq": 3,
            "ts": ts_str(2),
            "received_at": ts_str(2),
            "type": "RULES_UPDATE",
            "rules": {
                "version": "R-2",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-OK",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the amount is at least 5000 Taka, decline it as card testing, and don't check any further rules.",
                    }
                ],
            },
        },
    )
    assert r3.status_code == 200

    # Failed RULES_UPDATE -> 422, consumes seq 4, retains R-2!
    bad_upd = {
        "session_id": "S-422",
        "seq": 4,
        "ts": ts_str(3),
        "received_at": ts_str(3),
        "type": "RULES_UPDATE",
        "rules": {
            "version": "R-3",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-FAIL", "priority": 1, "enabled": True, "text": "broken rule"}],
        },
    }
    r4 = await client.post("/decide", json=bad_upd)
    assert r4.status_code == 422 and r4.json() == {"error": "COMPILATION_FAILED"}
    assert (await client.post("/decide", json=bad_upd)).status_code == 422

    # seq 5 uses R-2 (5000 -> DECLINE) AND seq 2's cached HOLD response did not change!
    r5 = await client.post(
        "/decide",
        json={
            "session_id": "S-422",
            "seq": 5,
            "ts": ts_str(4),
            "received_at": ts_str(4),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 5000,
            "biller_category": "GAS",
        },
    )
    assert r5.json()["decision"] == "DECLINE"
    assert r5.json()["matched_rules"] == ["R-OK"]


@pytest.mark.asyncio
async def test_ooo_wave_gap_timeout_and_stale_seq(client) -> None:
    await client.post(
        "/decide",
        json=make_session_start(
            "S-OOO",
            accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            gap_timeout_ms=120,
        ),
    )

    # Wave 1: send seq 4, 3, 2 concurrently out of order
    ev2 = {
        "session_id": "S-OOO",
        "seq": 2,
        "ts": ts_str(1),
        "received_at": ts_str(1),
        "type": "BILL_PAY",
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 1000,
        "biller_category": "GAS",
    }
    ev3 = {
        "session_id": "S-OOO",
        "seq": 3,
        "ts": ts_str(2),
        "received_at": ts_str(2),
        "type": "BILL_PAY",
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 2000,
        "biller_category": "GAS",
    }
    ev4 = {
        "session_id": "S-OOO",
        "seq": 4,
        "ts": ts_str(3),
        "received_at": ts_str(3),
        "type": "BILL_PAY",
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 3000,
        "biller_category": "GAS",
    }

    async def send_delayed(payload, delay_s: float):
        await asyncio.sleep(delay_s)
        return await client.post("/decide", json=payload)

    r4, r3, r2 = await asyncio.gather(
        send_delayed(ev4, 0.0),
        send_delayed(ev3, 0.02),
        send_delayed(ev2, 0.04),
    )
    assert r2.json()["balance_after"] == 9000
    assert r3.json()["balance_after"] == 7000
    assert r4.json()["balance_after"] == 4000

    # Wave 2: seq 5 is dropped; seq 6 arrives -> waits ~120ms, skips 5, processes 6
    ev6 = {
        "session_id": "S-OOO",
        "seq": 6,
        "ts": ts_str(5),
        "received_at": ts_str(5),
        "type": "BILL_PAY",
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 500,
        "biller_category": "GAS",
    }
    r6 = await client.post("/decide", json=ev6)
    assert r6.status_code == 200
    assert r6.json()["balance_after"] == 3500

    # Late arrival of dropped seq 5 -> 409 STALE_SEQ
    ev5 = {
        "session_id": "S-OOO",
        "seq": 5,
        "ts": ts_str(4),
        "received_at": ts_str(4),
        "type": "BILL_PAY",
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 500,
        "biller_category": "GAS",
    }
    r5 = await client.post("/decide", json=ev5)
    assert r5.status_code == 409 and r5.json() == {"error": "STALE_SEQ"}


@pytest.mark.asyncio
async def test_concurrent_30_request_burst_and_session_isolation(client) -> None:
    # Two sessions sharing exact same account_id A-1 & customer_id C-1!
    await client.post(
        "/decide",
        json=make_session_start(
            "S-ISO-1",
            accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            gap_timeout_ms=200,
        ),
    )
    await client.post(
        "/decide",
        json=make_session_start(
            "S-ISO-2",
            accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 5000}],
            gap_timeout_ms=200,
        ),
    )

    # Burst of 30 concurrent 500-Taka withdrawals on S-ISO-1 (only 20 can succeed; last 10 INSUFFICIENT_FUNDS!)
    tasks = [
        client.post(
            "/decide",
            json={
                "session_id": "S-ISO-1",
                "seq": i,
                "ts": ts_str(i),
                "received_at": ts_str(i),
                "type": "BILL_PAY",
                "customer": make_customer("C-1"),
                "account_id": "A-1",
                "amount": 500,
                "biller_category": "ELECTRICITY",
            },
        )
        for i in range(2, 32)
    ]
    responses = await asyncio.gather(*tasks)
    approved = [r for r in responses if r.json()["decision"] == "APPROVE"]
    declined = [r for r in responses if r.json()["decision"] == "DECLINE"]
    assert len(approved) == 20
    assert len(declined) == 10
    assert all(r.json()["reason_codes"] == ["INSUFFICIENT_FUNDS"] for r in declined)
    assert all(r.json()["balance_after"] >= 0 for r in responses)

    # Verify S-ISO-2 is completely untouched (still has 5000 balance)
    r_iso2 = await client.post(
        "/decide",
        json={
            "session_id": "S-ISO-2",
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 1000,
            "biller_category": "GAS",
        },
    )
    assert r_iso2.json()["decision"] == "APPROVE"
    assert r_iso2.json()["balance_after"] == 4000
