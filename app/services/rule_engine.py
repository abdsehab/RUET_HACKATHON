"""Deterministic rule evaluation engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models.rules import (
    AllCondition,
    AnyCondition,
    CompiledRuleset,
    ConditionNode,
    LeafCondition,
    NotCondition,
)
from app.utils.comparison import eval_operator


@dataclass(frozen=True)
class RuleEvaluationResult:
    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool


def evaluate_condition(node: ConditionNode, fact_lookup: dict[str, Any]) -> bool:
    """Recursively evaluate a compiled condition AST against event/fact values."""
    if isinstance(node, LeafCondition):
        fact_val = fact_lookup.get(node.fact, None)
        return eval_operator(fact_val, node.op, node.value)
    if isinstance(node, AllCondition):
        return all(evaluate_condition(child, fact_lookup) for child in node.all)
    if isinstance(node, AnyCondition):
        return any(evaluate_condition(child, fact_lookup) for child in node.any)
    if isinstance(node, NotCondition):
        return not evaluate_condition(node.not_, fact_lookup)
    return False


def evaluate_ruleset(
    ruleset: CompiledRuleset | None,
    default_decision: str,
    default_reason: str,
    fact_lookup: dict[str, Any],
) -> RuleEvaluationResult:
    """Evaluate all enabled rules in priority order."""
    if ruleset is None:
        return RuleEvaluationResult(
            decision=default_decision,
            reason_codes=[default_reason],
            matched_rules=[],
            freeze=False,
        )

    matched_rules: list[str] = []
    matched_reasons: list[str] = []
    matched_decline_freeze = False
    decision = ruleset.default.decision

    for rule in ruleset.rules:
        if not rule.enabled:
            continue
        if evaluate_condition(rule.when, fact_lookup):
            matched_rules.append(rule.id)
            decision = rule.then.decision
            if rule.then.reason != "NONE" and rule.then.reason not in matched_reasons:
                matched_reasons.append(rule.then.reason)
            if rule.then.decision == "DECLINE" and rule.then.freeze:
                matched_decline_freeze = True
            if rule.stop:
                break

    if not matched_rules:
        return RuleEvaluationResult(
            decision=ruleset.default.decision,
            reason_codes=[ruleset.default.reason],
            matched_rules=[],
            freeze=False,
        )

    reason_codes = matched_reasons if matched_reasons else ["NONE"]
    freeze = decision == "DECLINE" and matched_decline_freeze
    return RuleEvaluationResult(
        decision=decision,
        reason_codes=reason_codes,
        matched_rules=matched_rules,
        freeze=freeze,
    )
