"""Rule compiler converting RawRulesetModel into CompiledRuleset."""

from __future__ import annotations

from app.core.exceptions import RuleCompilationError
from app.models.rules import (
    CompiledOutcome,
    CompiledRule,
    CompiledRuleset,
    RawRuleModel,
    RawRulesetModel,
)
from app.services.rule_parser import collect_graded_facts, parse_condition_tree
from app.services.rule_tokenizer import extract_rule_parts


def compile_single_rule(raw_rule: RawRuleModel) -> CompiledRule:
    """Compile a single spoken-English rule into an executable CompiledRule."""
    parts = extract_rule_parts(raw_rule.text)
    when_ast = parse_condition_tree(parts.condition_text, parts.strings)

    facts_set: set[str] = set()
    collect_graded_facts(when_ast, facts_set)

    return CompiledRule(
        id=raw_rule.id,
        priority=raw_rule.priority,
        enabled=raw_rule.enabled,
        when=when_ast,
        then=CompiledOutcome(
            decision=parts.decision,
            reason=parts.reason,
            freeze=parts.freeze,
        ),
        stop=parts.stop,
        referenced_graded_facts=sorted(facts_set),
    )


def compile_ruleset(raw_ruleset: RawRulesetModel) -> CompiledRuleset:
    """Compile an entire ruleset, sorting rules by (priority, Unicode code-point id).

    Raises RuleCompilationError (HTTP 422) if any rule cannot be compiled.
    """
    compiled_rules: list[CompiledRule] = []
    enabled_facts: set[str] = set()

    for raw_rule in raw_ruleset.rules:
        compiled = compile_single_rule(raw_rule)
        compiled_rules.append(compiled)
        if compiled.enabled:
            enabled_facts.update(compiled.referenced_graded_facts)

    # Sort once at compile time: lower priority first, ties broken by rule id ascending
    compiled_rules.sort(key=lambda r: (r.priority, r.id))

    if not isinstance(raw_ruleset.default.decision, str) or not isinstance(
        raw_ruleset.default.reason, str
    ):
        raise RuleCompilationError("Invalid ruleset default")

    return CompiledRuleset(
        version=raw_ruleset.version,
        default=raw_ruleset.default,
        rules=compiled_rules,
        enabled_graded_facts=sorted(enabled_facts),
    )
