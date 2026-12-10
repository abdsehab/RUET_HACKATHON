"""Pydantic v2 response models matching the official HTTP contract."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class FreezeAction(BaseModel):
    type: Literal["FREEZE"] = "FREEZE"
    account_id: str


class ErrorResponse(BaseModel):
    error: str


def build_ack_response() -> dict[str, Any]:
    """Exact response dict for non-money events."""
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def build_money_response(
    *,
    decision: str,
    reason_codes: list[str],
    matched_rules: list[str],
    actions: list[dict[str, str]],
    balance_after: int,
    explanation: str,
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Exact response dict for money events."""
    resp: dict[str, Any] = {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "actions": actions,
        "balance_after": balance_after,
        "explanation": explanation,
    }
    if facts is not None:
        resp["facts"] = facts
    return resp
