"""Comprehensive natural-language compilation tests across all §1.7 & §2 keyword patterns."""

from __future__ import annotations

import pytest

from app.models.rules import RawRuleModel
from app.services.rule_compiler import compile_single_rule


@pytest.mark.parametrize(
    ("rule_text", "expected_fact", "expected_op", "expected_val", "expected_decision", "expected_reason", "expected_stop"),
    [
        (
            "If the available balance just before this event is less than 5000 Taka, hold it for the analysts as dormant reactivation, and keep checking the rest.",
            "account.balance",
            "lt",
            5000,
            "HOLD",
            "DORMANT_REACTIVATION",
            False,
        ),
        (
            "Approve it with no fraud reason when the hour a clock in Dhaka showed is at least 9 and the hour a clock in Dhaka showed is at most 17. Once that matches, don't check any further rules.",
            None,
            None,
            None,
            "APPROVE",
            "NONE",
            True,
        ),
        (
            'If the memo is missing or null, hold it for the analysts as mule activity, and keep checking the rest.',
            "event.memo",
            "is_missing",
            None,
            "HOLD",
            "MULE_ACTIVITY",
            False,
        ),
        (
            'If the amount equals the string "7000", decline it as card testing, and don\'t check any further rules.',
            "event.amount",
            "eq",
            "7000",
            "DECLINE",
            "CARD_TESTING",
            True,
        ),
        (
            "If the number of small card payments (at most 100 Taka) of the same card in the 10 minutes before this event is 3 or more, decline it as card testing, freeze the account, and don't check any further rules.",
            "f.small_card_10m",
            "gte",
            3,
            "DECLINE",
            "CARD_TESTING",
            True,
        ),
        (
            "If the largest card payment of the same card in the 120 minutes before this event (including this one) is more than 25000 Taka, hold it for the analysts as card testing, and keep checking the rest.",
            "f.card_max_120m",
            "gt",
            25000,
            "HOLD",
            "CARD_TESTING",
            False,
        ),
        (
            "If the number of different accounts sending transfers to the same payee account in the 60 minutes before this event (including this one) is 4 or more, decline it as mule activity, and don't check any further rules.",
            "f.senders_to_cp_60m",
            "gte",
            4,
            "DECLINE",
            "MULE_ACTIVITY",
            True,
        ),
        (
            "If the sum of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event (including this one) is at least 80000 Taka, decline it as dormant reactivation, and don't check any further rules.",
            "f.out_sum_30m_inc",
            "gte",
            80000,
            "DECLINE",
            "DORMANT_REACTIVATION",
            True,
        ),
        (
            "If the customer's age band is aged 60 or more, hold it for the analysts as a social engineering scam, and keep checking the rest.",
            "event.customer.age_band",
            "eq",
            "60+",
            "HOLD",
            "SOCIAL_ENGINEERING_SCAM",
            False,
        ),
        (
            'If the merchant\'s country is none of these: "BD", decline it as card testing, and don\'t check any further rules.',
            "event.merchant.country",
            "not_in",
            ["BD"],
            "DECLINE",
            "CARD_TESTING",
            True,
        ),
        (
            "If the customer last added this payee as a beneficiary 15 minutes ago or less, hold it for the analysts as a social engineering scam, and keep checking the rest.",
            "counterparty.mins_since_beneficiary_add",
            "lte",
            15,
            "HOLD",
            "SOCIAL_ENGINEERING_SCAM",
            False,
        ),
        (
            'If the last password reset method of the same customer equals "CALL_CENTER", hold it for the analysts as an account takeover, and keep checking the rest.',
            "f.last_reset_method",
            "eq",
            "CALL_CENTER",
            "HOLD",
            "ACCOUNT_TAKEOVER",
            False,
        ),
    ],
)
def test_diverse_natural_language_rules(
    rule_text: str,
    expected_fact: str | None,
    expected_op: str | None,
    expected_val: object,
    expected_decision: str,
    expected_reason: str,
    expected_stop: bool,
) -> None:
    compiled = compile_single_rule(
        RawRuleModel(id="R-TEST", priority=10, enabled=True, text=rule_text)
    )
    assert compiled.then.decision == expected_decision
    assert compiled.then.reason == expected_reason
    assert compiled.stop is expected_stop
    if expected_fact is not None:
        assert compiled.when.fact == expected_fact  # type: ignore[union-attr]
        assert compiled.when.op == expected_op  # type: ignore[union-attr]
        assert compiled.when.value == expected_val  # type: ignore[union-attr]


def test_five_level_nested_rule_compilation() -> None:
    text = (
        "If all of these: "
        "the customer is elderly, "
        "either the amount is at least 20000 Taka or both the rail is RTGS and it is not the case that the event was made at the customer's home city, "
        "and any one of these: the customer's SIM was swapped 30 minutes ago or less, the customer's password was reset 30 minutes ago or less, "
        "then decline it as an account takeover, freeze the account, and don't check any further rules."
    )
    compiled = compile_single_rule(
        RawRuleModel(id="R-NEST5", priority=1, enabled=True, text=text)
    )
    assert compiled.then.decision == "DECLINE"
    assert compiled.then.freeze is True
    assert compiled.stop is True
    assert compiled.referenced_graded_facts == [
        "f.mins_since_reset",
        "f.mins_since_sim_swap",
        "txn.geo_is_home",
    ]
