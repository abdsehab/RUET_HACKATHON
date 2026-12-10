"""Strict JSON-typed operator comparison functions per Rule Language §1.4."""

from __future__ import annotations

import unicodedata
from typing import Any


def is_strict_int(value: Any) -> bool:
    """Return True iff value is an exact integer (and NOT a boolean)."""
    return type(value) is int


def is_strict_bool(value: Any) -> bool:
    """Return True iff value is a boolean."""
    return type(value) is bool


def is_strict_str(value: Any) -> bool:
    """Return True iff value is a string."""
    return type(value) is str


def is_scalar_json(value: Any) -> bool:
    """Return True iff value is a valid non-null JSON scalar (str, int, bool)."""
    return type(value) in (str, int, bool)


def strict_equal(a: Any, b: Any) -> bool:
    """Strict JSON-type-aware equality: booleans are never equal to ints."""
    if type(a) is not type(b):
        return False
    if type(a) not in (str, int, bool):
        return False
    return bool(a == b)


def eval_operator(fact_val: Any, op: str, target_val: Any) -> bool:
    """Evaluate a single rule leaf condition per Rule Language §1.4.

    Missing, null, and type-incompatible values evaluate to False for every
    operator except `is_missing`.
    """
    if op == "is_missing":
        return fact_val is None

    if fact_val is None or not is_scalar_json(fact_val):
        return False

    if op == "eq":
        return strict_equal(fact_val, target_val)

    if op == "neq":
        if not is_scalar_json(target_val) or type(fact_val) is not type(target_val):
            return False
        return bool(fact_val != target_val)

    if op in ("gt", "gte", "lt", "lte"):
        if not is_strict_int(fact_val) or not is_strict_int(target_val):
            return False
        if op == "gt":
            return bool(fact_val > target_val)
        if op == "gte":
            return bool(fact_val >= target_val)
        if op == "lt":
            return bool(fact_val < target_val)
        return bool(fact_val <= target_val)

    if op == "in":
        if type(target_val) is not list:
            return False
        return any(strict_equal(fact_val, item) for item in target_val)

    if op == "not_in":
        if type(target_val) is not list:
            return False
        return not any(strict_equal(fact_val, item) for item in target_val)

    if op == "contains_any":
        if not is_strict_str(fact_val) or type(target_val) is not list:
            return False
        if len(target_val) == 0:
            return False
        haystack = unicodedata.normalize("NFC", fact_val).lower()
        for item in target_val:
            if is_strict_str(item):
                needle = unicodedata.normalize("NFC", item).lower()
                if needle in haystack:
                    return True
        return False

    return False
