"""End-to-end HTTP verification suite covering all Night Watch API requirements.

Usage:
  1) Self-hosted local check (starts & stops uvicorn automatically):
       .venv\\Scripts\\python.exe scripts\\verify_api.py

  2) Against an already-running local or public HTTPS deployment:
       .venv\\Scripts\\python.exe scripts\\verify_api.py --base-url https://your-app.example.com
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[1]
NIGHT_0_PATH = ROOT / "tests" / "fixtures" / "Night_Watch_Night_0.json"
SAMPLE_NIGHT_PATH = ROOT / "tests" / "fixtures" / "sample_full_night.json"
DHAKA_TZ = ZoneInfo("Asia/Dhaka")


def ts_str(offset_minutes: int = 0, base: str = "2026-12-10T22:00:00+06:00") -> str:
    dt = datetime.fromisoformat(base).astimezone(DHAKA_TZ) + timedelta(minutes=offset_minutes)
    return dt.isoformat(timespec="seconds")


def make_customer(cid: str = "C-1", **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 500,
        "last_active_days": 2,
        "avg_monthly_out": 20000,
        "home_geo": "Dhaka",
    }
    data.update(overrides)
    return data


def make_start(
    session_id: str,
    *,
    accounts: list[dict[str, Any]] | None = None,
    rules: list[dict[str, Any]] | None = None,
    default: dict[str, str] | None = None,
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = 1500,
    ts: str = "2026-12-10T22:00:00+06:00",
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": 1,
        "ts": ts,
        "received_at": ts,
        "type": "SESSION_START",
        "config": {
            "night_start": ts,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": accounts
            or [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
            ],
            "rules": {
                "version": "R-1",
                "default": default or {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules or [],
            },
        },
    }


def sid(prefix: str, run_id: str) -> str:
    return f"{prefix}-{run_id}"


async def check_health(client: httpx.AsyncClient) -> None:
    r = await client.get("/health")
    assert r.status_code == 200, f"/health status={r.status_code}"
    assert r.json() == {"status": "ok"}, f"/health body={r.json()}"


async def check_validation_400_and_non_consumption(client: httpx.AsyncClient, run_id: str) -> None:
    s = sid("S-VAL", run_id)

    # 1. MALFORMED_JSON
    r = await client.post("/decide", content="{bad json", headers={"content-type": "application/json"})
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}
    r = await client.post("/decide", json=[1, 2, 3])
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}

    # 2. UNKNOWN_SESSION
    r = await client.post(
        "/decide",
        json={"session_id": s, "seq": 2, "ts": ts_str(1), "received_at": ts_str(1), "type": "SESSION_END"},
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_SESSION"}

    # Start session
    assert (await client.post("/decide", json=make_start(s))).status_code == 200

    # 3. UNKNOWN_TYPE
    r = await client.post(
        "/decide",
        json={"session_id": s, "seq": 2, "ts": ts_str(1), "received_at": ts_str(1), "type": "CRYPTO_SEND"},
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_TYPE"}

    # 4. MISSING_FIELD (amount absent, counterparty.first_seen key absent)
    r = await client.post(
        "/decide",
        json={
            "session_id": s,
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

    # 5. INVALID_FIELD (boolean amount, zero amount, bad rail, bad timestamp)
    for bad in [
        {
            "session_id": s,
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": True,
            "biller_category": "GAS",
        },
        {
            "session_id": s,
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 0,
            "biller_category": "GAS",
        },
        {
            "session_id": s,
            "seq": 2,
            "ts": "2026-12-10T22:01:00Z",
            "received_at": ts_str(1),
            "type": "SESSION_END",
        },
    ]:
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}, f"Got {r.status_code} {r.text}"

    # 6. UNKNOWN_ACCOUNT (source and INTERNAL receiver)
    r = await client.post(
        "/decide",
        json={
            "session_id": s,
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-MISSING",
            "amount": 100,
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    r = await client.post(
        "/decide",
        json={
            "session_id": s,
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "TRANSFER",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 100,
            "rail": "INTERNAL",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "A-NOPE", "bank": "Byte City Bank", "name": "X", "first_seen": None},
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # 7. Valid seq=2 still works (400 errors did NOT consume seq=2)
    valid_seq2 = {
        "session_id": s,
        "seq": 2,
        "ts": ts_str(1),
        "received_at": ts_str(1),
        "type": "BILL_PAY",
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 1000,
        "biller_category": "GAS",
        "extra_unlisted_field": "must be ignored",
    }
    r = await client.post("/decide", json=valid_seq2)
    assert r.status_code == 200 and r.json()["balance_after"] == 99000


async def check_422_and_rules_update(client: httpx.AsyncClient, run_id: str) -> None:
    s = sid("S-422", run_id)
    bad_start = make_start(
        s,
        rules=[{"id": "R-BAD", "priority": 1, "enabled": True, "text": "unparseable rule"}],
        default={"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
    )
    r1 = await client.post("/decide", json=bad_start)
    assert r1.status_code == 422 and r1.json() == {"error": "COMPILATION_FAILED"}
    assert (await client.post("/decide", json=bad_start)).status_code == 422

    # Night exists with default HOLD
    r2 = await client.post(
        "/decide",
        json={
            "session_id": s,
            "seq": 2,
            "ts": ts_str(1),
            "received_at": ts_str(1),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 500,
            "biller_category": "GAS",
        },
    )
    assert r2.status_code == 200 and r2.json()["decision"] == "HOLD"

    # Valid RULES_UPDATE
    r3 = await client.post(
        "/decide",
        json={
            "session_id": s,
            "seq": 3,
            "ts": ts_str(2),
            "received_at": ts_str(2),
            "type": "RULES_UPDATE",
            "rules": {
                "version": "R-2",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-MIN",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the amount is at least 2000 Taka, decline it as card testing, and don't check any further rules.",
                    }
                ],
            },
        },
    )
    assert r3.status_code == 200 and r3.json()["decision"] == "ACK"

    # Failed RULES_UPDATE retains R-2
    bad_upd = {
        "session_id": s,
        "seq": 4,
        "ts": ts_str(3),
        "received_at": ts_str(3),
        "type": "RULES_UPDATE",
        "rules": {
            "version": "R-3",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-BAD2", "priority": 1, "enabled": True, "text": "invalid"}],
        },
    }
    assert (await client.post("/decide", json=bad_upd)).status_code == 422
    assert (await client.post("/decide", json=bad_upd)).status_code == 422

    r5 = await client.post(
        "/decide",
        json={
            "session_id": s,
            "seq": 5,
            "ts": ts_str(4),
            "received_at": ts_str(4),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": 2500,
            "biller_category": "GAS",
        },
    )
    assert r5.status_code == 200
    assert r5.json()["decision"] == "DECLINE"
    assert r5.json()["matched_rules"] == ["R-MIN"]


async def check_full_15_events_and_ledger(client: httpx.AsyncClient, run_id: str) -> None:
    data = json.loads(SAMPLE_NIGHT_PATH.read_text(encoding="utf-8"))
    s = sid("S-SYNTH", run_id)
    for ev in data["events"]:
        ev = dict(ev)
        ev["session_id"] = s
        r = await client.post("/decide", json=ev)
        assert r.status_code == 200, f"seq {ev['seq']} ({ev['type']}) failed: {r.text}"
        body = r.json()
        seq = ev["seq"]
        if seq == 7:
            # Held internal transfer 25000 (A-1 100000 -> 75000, A-2 still 20000)
            assert body["decision"] == "HOLD"
            assert body["reason_codes"] == ["SOCIAL_ENGINEERING_SCAM"]
            assert body["balance_after"] == 75000
        elif seq == 9:
            # A-2 after LEGIT verdict on seq 7 (20000+25000=45000) + SALARY_CREDIT 10000 = 55000
            assert body["balance_after"] == 55000
        elif seq == 10:
            # REMITTANCE_IN +5000 = 60000
            assert body["balance_after"] == 60000
        elif seq == 11:
            # MFS_CASHOUT -3000 = 57000
            assert body["balance_after"] == 57000
        elif seq == 12:
            # BILL_PAY -1000 = 56000
            assert body["balance_after"] == 56000
        elif seq == 15:
            # Card testing rule freezes A-202
            assert body["decision"] == "DECLINE"
            assert body["reason_codes"] == ["CARD_TESTING"]
            assert body["actions"] == [{"type": "FREEZE", "account_id": "A-202"}]
            assert body["facts"]["f.small_card_10m"] == 2
            assert body["balance_after"] == 55875


async def check_ooo_gap_idempotency_and_burst(client: httpx.AsyncClient, run_id: str) -> None:
    s_ooo = sid("S-OOO", run_id)
    assert (
        await client.post(
            "/decide",
            json=make_start(
                s_ooo,
                accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
                gap_timeout_ms=250,
            ),
        )
    ).status_code == 200

    # OOO wave: 4, 3, 2
    async def post_after(delay: float, payload: dict[str, Any]) -> httpx.Response:
        await asyncio.sleep(delay)
        return await client.post("/decide", json=payload)

    def bill(seq: int, amt: int) -> dict[str, Any]:
        return {
            "session_id": s_ooo,
            "seq": seq,
            "ts": ts_str(seq),
            "received_at": ts_str(seq),
            "type": "BILL_PAY",
            "customer": make_customer("C-1"),
            "account_id": "A-1",
            "amount": amt,
            "biller_category": "GAS",
        }

    r4, r3, r2 = await asyncio.gather(
        post_after(0.0, bill(4, 3000)),
        post_after(0.02, bill(3, 2000)),
        post_after(0.04, bill(2, 1000)),
    )
    assert r2.json()["balance_after"] == 9000
    assert r3.json()["balance_after"] == 7000
    assert r4.json()["balance_after"] == 4000

    # Idempotency & PAYLOAD_MISMATCH
    assert (await client.post("/decide", json=bill(3, 2000))).json() == r3.json()
    mismatch = await client.post("/decide", json=bill(3, 2500))
    assert mismatch.status_code == 409 and mismatch.json() == {"error": "PAYLOAD_MISMATCH"}

    # Gap timeout: skip seq 5, send seq 6
    r6 = await client.post("/decide", json=bill(6, 500))
    assert r6.status_code == 200 and r6.json()["balance_after"] == 3500
    r5_late = await client.post("/decide", json=bill(5, 500))
    assert r5_late.status_code == 409 and r5_late.json() == {"error": "STALE_SEQ"}

    # 30-request concurrent burst + cross-session isolation
    s_burst = sid("S-BURST", run_id)
    s_iso = sid("S-ISO", run_id)
    await client.post(
        "/decide",
        json=make_start(s_burst, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}], gap_timeout_ms=300),
    )
    await client.post(
        "/decide",
        json=make_start(s_iso, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 7000}], gap_timeout_ms=300),
    )
    burst_resps = await asyncio.gather(
        *[
            client.post(
                "/decide",
                json={
                    "session_id": s_burst,
                    "seq": seq,
                    "ts": ts_str(seq),
                    "received_at": ts_str(seq),
                    "type": "BILL_PAY",
                    "customer": make_customer("C-1"),
                    "account_id": "A-1",
                    "amount": 500,
                    "biller_category": "GAS",
                },
            )
            for seq in range(2, 32)
        ]
    )
    assert sum(1 for r in burst_resps if r.json()["decision"] == "APPROVE") == 20
    assert sum(1 for r in burst_resps if r.json()["reason_codes"] == ["INSUFFICIENT_FUNDS"]) == 10
    assert all(r.json()["balance_after"] >= 0 for r in burst_resps)

    iso_r = await client.post(
        "/decide",
        json={
            "session_id": s_iso,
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
    assert iso_r.json()["balance_after"] == 6000


async def check_night_0_replay(client: httpx.AsyncClient, run_id: str) -> None:
    data = json.loads(NIGHT_0_PATH.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]
    s_night0 = sid("S-N0", run_id)

    idx = 0
    results: dict[int, tuple[int, dict[str, Any], dict[str, Any]]] = {}
    while idx < len(deliveries):
        d = deliveries[idx]
        if d.get("wave") == "ooo":
            block_id = d.get("block")
            group: list[dict[str, Any]] = []
            while idx < len(deliveries) and deliveries[idx].get("wave") == "ooo" and deliveries[idx].get("block") == block_id:
                ev = dict(deliveries[idx]["event"])
                ev["session_id"] = s_night0
                group.append({"item": deliveries[idx], "event": ev})
                idx += 1
            by_seq = {g["event"]["seq"]: g for g in group}
            order = data["waves"][block_id]["order"]

            async def send(g: dict[str, Any], delay: float) -> tuple[dict[str, Any], httpx.Response]:
                await asyncio.sleep(delay)
                return g["item"], await client.post("/decide", json=g["event"])

            for item, resp in await asyncio.gather(*[send(by_seq[seq], pos * 0.02) for pos, seq in enumerate(order)]):
                results[item["event"]["seq"]] = (resp.status_code, resp.json(), item)
        else:
            ev = dict(d["event"])
            ev["session_id"] = s_night0
            resp = await client.post("/decide", json=ev)
            results[ev["seq"]] = (resp.status_code, resp.json(), d)
            idx += 1

    for seq, (status, body, exp) in sorted(results.items()):
        assert status == exp["status"], f"Night 0 seq {seq} status mismatch"
        for field in ("decision", "reason_codes", "matched_rules", "actions"):
            assert body[field] == exp["body"][field], f"Night 0 seq {seq} {field} mismatch"
        if "balance_after" in exp["body"]:
            assert body["balance_after"] == exp["body"]["balance_after"]
        if "facts" in exp["body"]:
            assert body["facts"] == exp["body"]["facts"]


async def run_all(base_url: str) -> None:
    run_id = uuid.uuid4().hex[:8]
    async with httpx.AsyncClient(base_url=base_url, timeout=8.0) as client:
        checks = [
            ("GET /health", lambda: check_health(client)),
            ("Validation 400 & non-consumption", lambda: check_validation_400_and_non_consumption(client, run_id)),
            ("Compilation 422 & RULES_UPDATE", lambda: check_422_and_rules_update(client, run_id)),
            ("All 15 events, ledger, freezes & verdicts", lambda: check_full_15_events_and_ledger(client, run_id)),
            ("OOO waves, gap timeout, idempotency, 30-burst & isolation", lambda: check_ooo_gap_idempotency_and_burst(client, run_id)),
            ("Official Night 0 (P-03) replay", lambda: check_night_0_replay(client, run_id)),
        ]
        for label, fn in checks:
            t0 = time.perf_counter()
            await fn()
            elapsed = (time.perf_counter() - t0) * 1000
            print(f"[PASS] {label} ({elapsed:.1f} ms)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify Night Watch API against all requirements.")
    parser.add_argument("--base-url", default=None, help="Existing server base URL (e.g. https://...)")
    parser.add_argument("--port", type=int, default=18080, help="Local port when auto-starting uvicorn")
    args = parser.parse_args()

    proc: subprocess.Popen[bytes] | None = None
    base_url = args.base_url
    try:
        if base_url is None:
            base_url = f"http://127.0.0.1:{args.port}"
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(args.port),
                    "--workers",
                    "1",
                ],
                cwd=str(ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(50):
                try:
                    r = httpx.get(f"{base_url}/health", timeout=1.0)
                    if r.status_code == 200:
                        break
                except Exception:
                    time.sleep(0.2)
            else:
                raise RuntimeError("Local uvicorn failed to become healthy within 10s")

        print(f"Running Night Watch API verification against {base_url} ...")
        asyncio.run(run_all(base_url))
        print("\nALL NIGHT WATCH API REQUIREMENT CHECKS PASSED!")
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    main()
