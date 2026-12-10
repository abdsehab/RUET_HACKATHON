"""Unit tests for rule tokenizer, parser, compiler, operators, and evaluation engine."""

from __future__ import annotations

import pytest

from app.core.exceptions import RuleCompilationError
from app.models.rules import (
    AllCondition,
    AnyCondition,
    LeafCondition,
    NotCondition,
    RawRuleModel,
    RawRulesetModel,
    RuleDefaultModel,
)
from app.services.rule_compiler import compile_ruleset, compile_single_rule
from app.services.rule_engine import evaluate_condition, evaluate_ruleset
from app.utils.comparison import eval_operator


class TestOperators:
    def test_eq_and_neq_strict_types(self) -> None:
        assert eval_operator(10, "eq", 10) is True
        assert eval_operator(True, "eq", 1) is False
        assert eval_operator(False, "eq", 0) is False
        assert eval_operator(True, "neq", 1) is False
        assert eval_operator("Dhaka", "eq", "Dhaka") is True
        assert eval_operator("Dhaka", "eq", "dhaka") is False
        assert eval_operator("Dhaka ", "eq", "Dhaka") is False
        assert eval_operator("Dhaka", "neq", "Rajshahi") is True
        assert eval_operator(None, "eq", None) is False
        assert eval_operator(None, "neq", "Dhaka") is False

    def test_numeric_comparisons_and_large_ints(self) -> None:
        big = 10**18 + 7
        assert eval_operator(big, "gt", 10**18) is True
        assert eval_operator(big, "gte", big) is True
        assert eval_operator(big, "lt", big) is False
        assert eval_operator(big, "lte", big) is True
        assert eval_operator(True, "gt", 0) is False
        assert eval_operator("500", "gt", 100) is False
        assert eval_operator(None, "lt", 100) is False

    def test_in_and_not_in(self) -> None:
        assert eval_operator("RTGS", "in", ["NPSB", "RTGS"]) is True
        assert eval_operator("BEFTN", "in", ["NPSB", "RTGS"]) is False
        assert eval_operator(1, "in", [True, "1"]) is False
        assert eval_operator("RTGS", "in", []) is False
        assert eval_operator("RTGS", "not_in", []) is True
        assert eval_operator(None, "not_in", []) is False
        assert eval_operator(None, "not_in", ["A"]) is False

    def test_contains_any_unicode_nfc_and_case(self) -> None:
        # Decomposed Unicode e + combining acute vs precomposed NFC
        decomposed = "cafe\u0301 bonus"
        precomposed = "CAF\u00c9"
        assert eval_operator(decomposed, "contains_any", [precomposed]) is True
        # Bangla string preserved & matched
        assert eval_operator("টাকা পাঠাও", "contains_any", ["টাকা"]) is True
        assert eval_operator("hello", "contains_any", [""]) is True
        assert eval_operator("hello", "contains_any", []) is False
        assert eval_operator(123, "contains_any", ["1"]) is False
        assert eval_operator(None, "contains_any", ["a"]) is False

    def test_is_missing(self) -> None:
        assert eval_operator(None, "is_missing", "ignored") is True
        assert eval_operator("", "is_missing", "ignored") is False
        assert eval_operator(0, "is_missing", "ignored") is False
        assert eval_operator(False, "is_missing", "ignored") is False


class TestConditionTreesAndPriority:
    def test_not_turns_missing_false_to_true(self) -> None:
        cond = NotCondition(not_=LeafCondition(fact="event.memo", op="neq", value="safe"))
        assert evaluate_condition(cond, {"event.memo": None}) is True

    def test_empty_all_and_any(self) -> None:
        assert evaluate_condition(AllCondition(all=[]), {}) is True
        assert evaluate_condition(AnyCondition(any=[]), {}) is False

    def test_priority_tie_breaking_and_stop(self) -> None:
        raw = RawRulesetModel(
            version="R-test",
            default=RuleDefaultModel(decision="APPROVE", reason="NONE"),
            rules=[
                RawRuleModel(
                    id="R-B",
                    priority=10,
                    enabled=True,
                    text="If the amount is at least 100 Taka, decline it as card testing, and don't check any further rules.",
                ),
                RawRuleModel(
                    id="R-A",
                    priority=10,
                    enabled=True,
                    text="If the amount is at least 100 Taka, hold it for the analysts as account takeover, and keep checking the rest.",
                ),
                RawRuleModel(
                    id="R-DISABLED",
                    priority=1,
                    enabled=False,
                    text="If the available balance is at least 0 Taka, decline it as mule activity, and don't check any further rules.",
                ),
            ],
        )
        compiled = compile_ruleset(raw)
        assert [r.id for r in compiled.rules] == ["R-DISABLED", "R-A", "R-B"]
        # Disabled rule's account.balance must NOT be in enabled_graded_facts
        assert compiled.enabled_graded_facts == []

        res = evaluate_ruleset(compiled, "APPROVE", "NONE", {"event.amount": 500})
        assert res.matched_rules == ["R-A", "R-B"]
        assert res.decision == "DECLINE"
        assert res.reason_codes == ["ACCOUNT_TAKEOVER", "CARD_TESTING"]


class TestNaturalLanguageCompiler:
    def test_night_0_r1_and_r2_exact_ast(self) -> None:
        r1 = compile_single_rule(
            RawRuleModel(
                id="R-ATO-02",
                priority=10,
                enabled=True,
                text=(
                    "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee "
                    "they have never paid before, and on top of both of those either the amount is 50000 Taka or more "
                    "or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments "
                    "or bill payments) in the 10 minutes before this one, then decline it as an account takeover, "
                    "freeze the account, and don't check any further rules."
                ),
            )
        )
        assert r1.then.decision == "DECLINE"
        assert r1.then.reason == "ACCOUNT_TAKEOVER"
        assert r1.then.freeze is True
        assert r1.stop is True
        assert r1.referenced_graded_facts == [
            "counterparty.is_new",
            "f.mins_since_sim_swap",
            "f.out_count_10m",
        ]
        assert isinstance(r1.when, AllCondition)
        assert len(r1.when.all) == 3

        r2 = compile_single_rule(
            RawRuleModel(
                id="R-ATO-02",
                priority=10,
                enabled=True,
                text=(
                    "Decline it as an account takeover and freeze the account when three things come together: "
                    "the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this "
                    "customer has never paid before, and either the amount is at least 50000 Taka or this account "
                    "already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) "
                    "in the 10 minutes before this one. Once that matches, don't check any further rules."
                ),
            )
        )
        assert r1.when == r2.when
        assert r1.then == r2.then
        assert r1.stop == r2.stop

    def test_varied_wording_lists_not_bangla_and_typed_mismatch(self) -> None:
        rule = compile_single_rule(
            RawRuleModel(
                id="R-SCAM-01",
                priority=5,
                enabled=True,
                text=(
                    'If both the customer is elderly and it is not the case that either the memo contains any of these, '
                    'ignoring case: "হেল্প", "urgent" or the payee\'s account is none of these: "X-1", "X-2", '
                    "hold it for the analysts as a social engineering scam, and keep checking the rest."
                ),
            )
        )
        assert rule.then.decision == "HOLD"
        assert rule.then.reason == "SOCIAL_ENGINEERING_SCAM"
        assert rule.stop is False
        assert evaluate_condition(
            rule.when,
            {
                "event.customer.segment": "ELDERLY",
                "event.memo": "normal payment",
                "event.counterparty.account_id": "X-1",
            },
        ) is True

    def test_typed_value_mismatch_and_empty_structures(self) -> None:
        r_mismatch = compile_single_rule(
            RawRuleModel(
                id="R-TYPE",
                priority=1,
                enabled=True,
                text="If whether the payee is new equals the number 1, approve it with no fraud reason, and don't check any further rules.",
            )
        )
        assert evaluate_condition(r_mismatch.when, {"counterparty.is_new": True}) is False

        r_empty_list = compile_single_rule(
            RawRuleModel(
                id="R-EMPTY-L",
                priority=1,
                enabled=True,
                text="If the memo is one of an empty list of values, which is never true, decline it as mule activity, and keep checking the rest.",
            )
        )
        assert evaluate_condition(r_empty_list.when, {"event.memo": "x"}) is False

        r_empty_all = compile_single_rule(
            RawRuleModel(
                id="R-EMPTY-G",
                priority=1,
                enabled=True,
                text="If all of an empty list of conditions are met, which is always true, approve it with no fraud reason, and keep checking the rest.",
            )
        )
        assert evaluate_condition(r_empty_all.when, {}) is True

    def test_unknown_table_fact_or_window_reads_missing_not_422(self) -> None:
        rule = compile_single_rule(
            RawRuleModel(
                id="R-UNK",
                priority=1,
                enabled=True,
                text=(
                    "If the external risk score is at least 90 or the number of outgoing payments "
                    "(transfers, MFS cash-outs, card payments or bill payments) from the same account "
                    "in the 45 minutes before this one is 3 or more, decline it as account takeover, "
                    "and don't check any further rules."
                ),
            )
        )
        assert rule.referenced_graded_facts == []
        assert evaluate_condition(rule.when, {}) is False

    def test_ambiguous_bare_and_or_fails_compilation(self) -> None:
        with pytest.raises(RuleCompilationError):
            compile_single_rule(
                RawRuleModel(
                    id="R-BAD",
                    priority=1,
                    enabled=True,
                    text=(
                        "If the amount is at least 100 Taka and the rail is RTGS or the customer is elderly, "
                        "decline it as account takeover, and don't check any further rules."
                    ),
                )
            )

    def test_missing_stop_or_freeze_on_hold_fails_compilation(self) -> None:
        with pytest.raises(RuleCompilationError):
            compile_single_rule(
                RawRuleModel(
                    id="R-NO-STOP",
                    priority=1,
                    enabled=True,
                    text="If the amount is at least 100 Taka, decline it as account takeover.",
                )
            )
        with pytest.raises(RuleCompilationError):
            compile_single_rule(
                RawRuleModel(
                    id="R-BAD-FREEZE",
                    priority=1,
                    enabled=True,
                    text="If the amount is at least 100 Taka, hold it for the analysts as account takeover and freeze the account, and keep checking the rest.",
                )
            )
