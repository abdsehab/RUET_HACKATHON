"""Official Night 0 (P-03) replay and verification test."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

NIGHT_0_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "Night_Watch_Night_0.json"


@pytest.mark.asyncio
async def test_night_0_exact_replay_with_ooo_and_duplicates(client) -> None:
    data: dict[str, Any] = json.loads(NIGHT_0_PATH.read_text(encoding="utf-8"))
    deliveries: list[dict[str, Any]] = data["deliveries"]

    # Group deliveries respecting the official out-of-order waves
    idx = 0
    results: dict[int, tuple[int, dict[str, Any], dict[str, Any]]] = {}

    while idx < len(deliveries):
        d = deliveries[idx]
        if d.get("wave") == "ooo":
            block_id = d.get("block")
            ooo_group: list[dict[str, Any]] = []
            while idx < len(deliveries) and deliveries[idx].get("wave") == "ooo" and deliveries[idx].get("block") == block_id:
                ooo_group.append(deliveries[idx])
                idx += 1

            # Send in the specified wave order (Night 0 wave 0 order is [4, 3])
            wave_order: list[int] = data["waves"][block_id]["order"]
            by_seq = {item["event"]["seq"]: item for item in ooo_group}

            async def send_with_stagger(item: dict[str, Any], delay: float):
                await asyncio.sleep(delay)
                resp = await client.post("/decide", json=item["event"])
                return item, resp

            coros = [
                send_with_stagger(by_seq[seq], pos * 0.02)
                for pos, seq in enumerate(wave_order)
            ]
            for item, resp in await asyncio.gather(*coros):
                results[item["event"]["seq"]] = (resp.status_code, resp.json(), item)
        else:
            resp = await client.post("/decide", json=d["event"])
            results[d["event"]["seq"]] = (resp.status_code, resp.json(), d)
            idx += 1

    # Compare every single graded field against Night_Watch_Night_0.json
    for seq, (status, body, expected_entry) in sorted(results.items()):
        exp_status = expected_entry["status"]
        exp_body = expected_entry["body"]
        assert status == exp_status, f"seq {seq}: expected status {exp_status}, got {status}"
        assert body["decision"] == exp_body["decision"], f"seq {seq}: decision mismatch"
        assert body["reason_codes"] == exp_body["reason_codes"], f"seq {seq}: reason_codes mismatch"
        assert body["matched_rules"] == exp_body["matched_rules"], f"seq {seq}: matched_rules mismatch"
        assert body["actions"] == exp_body["actions"], f"seq {seq}: actions mismatch"
        if "balance_after" in exp_body:
            assert body["balance_after"] == exp_body["balance_after"], f"seq {seq}: balance_after mismatch"
        if "facts" in exp_body:
            assert body["facts"] == exp_body["facts"], f"seq {seq}: facts mismatch"
        if "explanation" in exp_body:
            assert isinstance(body["explanation"], str) and len(body["explanation"]) > 0

    # Also test idempotent duplicate replay of seq 6 after Night 0 ends
    seq6 = next(d for d in deliveries if d["event"]["seq"] == 6)
    dup_resp = await client.post("/decide", json=seq6["event"])
    assert dup_resp.status_code == 200
    assert dup_resp.json()["facts"] == seq6["body"]["facts"]
    assert dup_resp.json()["balance_after"] == seq6["body"]["balance_after"]
