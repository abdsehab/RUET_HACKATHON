"""Pydantic v2 models for rulesets and compiled rule ASTs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class RuleDefaultModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    decision: Literal["APPROVE", "HOLD", "DECLINE"]
    reason: str


class RawRuleModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    priority: int
    enabled: bool
    text: str


class RawRulesetModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: str
    default: RuleDefaultModel
    rules: list[RawRuleModel]


class LeafCondition(BaseModel):
    fact: str
    op: Literal[
        "eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"
    ]
    value: Any = None


class AllCondition(BaseModel):
    all: list[ConditionNode]


class AnyCondition(BaseModel):
    any: list[ConditionNode]


class NotCondition(BaseModel):
    not_: ConditionNode


ConditionNode = LeafCondition | AllCondition | AnyCondition | NotCondition
AllCondition.model_rebuild()
AnyCondition.model_rebuild()
NotCondition.model_rebuild()


class CompiledOutcome(BaseModel):
    decision: Literal["APPROVE", "HOLD", "DECLINE"]
    reason: str
    freeze: bool = False


class CompiledRule(BaseModel):
    id: str
    priority: int
    enabled: bool
    when: ConditionNode
    then: CompiledOutcome
    stop: bool
    referenced_graded_facts: list[str]


class CompiledRuleset(BaseModel):
    version: str
    default: RuleDefaultModel
    rules: list[CompiledRule]
    enabled_graded_facts: list[str]
