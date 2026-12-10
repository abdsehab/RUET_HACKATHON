"""Single-event deterministic state transition and decision pipeline (Problem Statement §10.2)."""

from __future__ import annotations

from typing import Any

from app.core.constants import MONEY_IN_TYPES, MONEY_OUT_TYPES
from app.core.exceptions import RuleCompilationError
from app.models.events import ValidatedEvent
from app.models.responses import build_ack_response, build_money_response
from app.models.session import SessionState
from app.services.analyst_service import process_analyst_verdict
from app.services.feature_engine import (
    compute_facts_and_lookup,
    make_history_entry,
    record_history_entry,
)
from app.services.hold_service import (
    consume_hold_capacity,
    create_hold,
    has_hold_capacity,
)
from app.services.idempotency_manager import store_response
from app.services.ledger_service import (
    credit_account,
    debit_account,
    freeze_account,
    get_available_balance,
    is_account_frozen,
    reserve_hold_amount,
)
from app.services.rule_compiler import compile_ruleset
from app.services.rule_engine import evaluate_ruleset


def _format_fact_val(val: Any) -> str:
    if val is None:
        return "null"
    if type(val) is bool:
        return "true" if val else "false"
    return str(val)


def _build_explanation(
    *,
    decision: str,
    reason_codes: list[str],
    matched_rules: list[str],
    facts: dict[str, Any] | None,
    system_note: str | None = None,
) -> str:
    if system_note:
        return system_note
    reason_str = ",".join(reason_codes)
    if matched_rules:
        rules_str = ",".join(matched_rules)
        base = f"{decision} by {rules_str} ({reason_str})"
    else:
        base = f"{decision} by default ({reason_str})"
    if facts:
        facts_str = ", ".join(f"{k}={_format_fact_val(v)}" for k, v in facts.items())
        return f"{base}; facts: {facts_str}."
    return f"{base}."


def process_event_in_order(
    session: SessionState, event: ValidatedEvent
) -> tuple[int, dict[str, Any]]:
    """Execute one validated event at its exact sequence turn under session.lock."""
    etype = event.type

    # 1. SESSION_START
    if etype == "SESSION_START":
        assert event.config is not None
        try:
            session.active_ruleset = compile_ruleset(event.config.rules)
        except RuleCompilationError:
            session.active_ruleset = None
            err_body = {"error": "COMPILATION_FAILED"}
            store_response(session, event, 422, err_body)
            return (422, err_body)
        record_history_entry(session, make_history_entry(event))
        ack = build_ack_response()
        store_response(session, event, 200, ack, decision="ACK")
        return (200, ack)

    # 2. SESSION_END
    if etype == "SESSION_END":
        session.ended = True
        record_history_entry(session, make_history_entry(event))
        ack = build_ack_response()
        store_response(session, event, 200, ack, decision="ACK")
        return (200, ack)

    # 3. RULES_UPDATE
    if etype == "RULES_UPDATE":
        assert event.rules is not None
        try:
            compiled = compile_ruleset(event.rules)
        except RuleCompilationError:
            # Keep previously active ruleset; event consumes seq and caches 422
            err_body = {"error": "COMPILATION_FAILED"}
            store_response(session, event, 422, err_body)
            return (422, err_body)
        session.active_ruleset = compiled
        record_history_entry(session, make_history_entry(event))
        ack = build_ack_response()
        store_response(session, event, 200, ack, decision="ACK")
        return (200, ack)

    # 4. Non-money operational events
    if etype not in MONEY_IN_TYPES and etype not in MONEY_OUT_TYPES:
        if etype == "BENEFICIARY_ADD":
            assert event.customer is not None and event.beneficiary is not None
            session.beneficiary_add_ts[(event.customer.id, event.beneficiary.account_id)] = event.ts
        elif etype == "ANALYST_VERDICT":
            process_analyst_verdict(session, event)
        record_history_entry(session, make_history_entry(event))
        ack = build_ack_response()
        store_response(session, event, 200, ack, decision="ACK")
        return (200, ack)

    # 5. Money-in events (Step 1 of §10.2)
    if etype in MONEY_IN_TYPES:
        assert event.account_id is not None and event.amount is not None
        balance_after = credit_account(session, event.account_id, event.amount)
        record_history_entry(session, make_history_entry(event))
        body = build_money_response(
            decision="APPROVE",
            reason_codes=["NONE"],
            matched_rules=[],
            actions=[],
            balance_after=balance_after,
            explanation=f"APPROVE incoming {etype} credit of {event.amount} Taka.",
        )
        store_response(session, event, 200, body, decision="APPROVE")
        return (200, body)

    # 6. Money-out events (Steps 2–7 of §10.2)
    assert event.account_id is not None and event.amount is not None
    account_id = event.account_id
    amount = event.amount

    # Step 2: Frozen account
    if is_account_frozen(session, account_id):
        bal = get_available_balance(session, account_id)
        record_history_entry(session, make_history_entry(event))
        body = build_money_response(
            decision="DECLINE",
            reason_codes=["ACCOUNT_FROZEN"],
            matched_rules=[],
            actions=[],
            balance_after=bal,
            explanation=f"DECLINE because account {account_id} is frozen.",
        )
        store_response(session, event, 200, body, decision="DECLINE")
        return (200, body)

    # Step 3: Insufficient funds
    avail = get_available_balance(session, account_id)
    if avail < amount:
        record_history_entry(session, make_history_entry(event))
        body = build_money_response(
            decision="DECLINE",
            reason_codes=["INSUFFICIENT_FUNDS"],
            matched_rules=[],
            actions=[],
            balance_after=avail,
            explanation=f"DECLINE due to insufficient funds: available {avail} < {amount}.",
        )
        store_response(session, event, 200, body, decision="DECLINE")
        return (200, body)

    # Step 4: Rule engine
    current_entry = make_history_entry(event)
    graded_facts = (
        session.active_ruleset.enabled_graded_facts if session.active_ruleset is not None else []
    )
    response_facts, rule_lookup = compute_facts_and_lookup(
        session, event, current_entry, graded_facts
    )
    eval_res = evaluate_ruleset(
        session.active_ruleset,
        session.config.rules.default.decision,
        session.config.rules.default.reason,
        rule_lookup,
    )

    decision = eval_res.decision
    reason_codes = list(eval_res.reason_codes)
    matched_rules = list(eval_res.matched_rules)
    freeze_requested = eval_res.freeze

    # Step 5: Hold capacity
    if decision == "HOLD":
        if has_hold_capacity(session, event.ts):
            consume_hold_capacity(session, event.ts)
        else:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]

    # Step 6: Freeze
    actions: list[dict[str, str]] = []
    if decision == "DECLINE" and freeze_requested:
        freeze_account(session, account_id)
        actions = [{"type": "FREEZE", "account_id": account_id}]

    # Step 7: Apply ledger effects & store
    if decision == "APPROVE":
        debit_account(session, account_id, amount)
        if etype == "TRANSFER" and event.rail == "INTERNAL" and event.counterparty is not None:
            credit_account(session, event.counterparty.account_id, amount)
    elif decision == "HOLD":
        reserve_hold_amount(session, account_id, amount)
        create_hold(session, event)

    balance_after = get_available_balance(session, account_id)
    record_history_entry(session, current_entry)

    explanation = _build_explanation(
        decision=decision,
        reason_codes=reason_codes,
        matched_rules=matched_rules,
        facts=response_facts,
    )
    body = build_money_response(
        decision=decision,
        reason_codes=reason_codes,
        matched_rules=matched_rules,
        actions=actions,
        balance_after=balance_after,
        facts=response_facts,
        explanation=explanation,
    )
    store_response(session, event, 200, body, decision=decision)
    return (200, body)
