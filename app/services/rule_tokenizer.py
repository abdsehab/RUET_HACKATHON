"""Deterministic tokenizer and outcome/condition splitter for Night Watch rules."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.exceptions import RuleCompilationError

_DECISION_MAP = {
    "approve": "APPROVE",
    "hold": "HOLD",
    "decline": "DECLINE",
}

_REASON_MAP = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}


@dataclass(frozen=True)
class ExtractedRuleParts:
    condition_text: str
    decision: str
    reason: str
    freeze: bool
    stop: bool
    strings: list[str]


def mask_quoted_strings(text: str) -> tuple[str, list[str]]:
    """Replace double-quoted strings with __STR_i__ placeholders, preserving exact text."""
    strings: list[str] = []
    result: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == '"':
            j = i + 1
            buf: list[str] = []
            closed = False
            while j < n:
                ch = text[j]
                if ch == "\\" and j + 1 < n:
                    next_ch = text[j + 1]
                    if next_ch in ('"', "\\"):
                        buf.append(next_ch)
                    elif next_ch == "n":
                        buf.append("\n")
                    elif next_ch == "t":
                        buf.append("\t")
                    else:
                        buf.append(next_ch)
                    j += 2
                    continue
                if ch == '"':
                    closed = True
                    j += 1
                    break
                buf.append(ch)
                j += 1
            if not closed:
                raise RuleCompilationError("Unterminated quoted string in rule text")
            idx = len(strings)
            strings.append("".join(buf))
            result.append(f"__STR_{idx}__")
            i = j
        else:
            result.append(text[i])
            i += 1
    return "".join(result), strings


def _extract_stop(text: str) -> tuple[str, bool]:
    """Extract the mandatory stop/continue phrase and return remaining text."""
    stop_pattern = re.compile(
        r"(?:,\s*(?:and\s+)?|\.\s*(?:once\s+(?:that|this|it)\s+matches,?\s*|"
        r"when\s+(?:that|this|it)\s+matches,?\s*|if\s+(?:that|this|it)\s+matches,?\s*|"
        r"after\s+that,?\s*|then\s+)?|\s+and\s+)?"
        r"\b(don't check any further rules|do not check any further rules|keep checking the rest)\b"
        r"\s*\.?",
        re.IGNORECASE,
    )
    matches = list(stop_pattern.finditer(text))
    if not matches:
        raise RuleCompilationError("Missing stop/continue instruction in rule text")
    if len(matches) > 1:
        raise RuleCompilationError("Multiple stop/continue instructions in rule text")
    m = matches[0]
    phrase = m.group(1).lower()
    stop = phrase in ("don't check any further rules", "do not check any further rules")
    remaining = (text[: m.start()] + " " + text[m.end() :]).strip()
    remaining = re.sub(r"\s+", " ", remaining).strip()
    return remaining, stop


def _parse_outcome_clause(clause: str) -> tuple[str, str, bool] | None:
    """Parse decision, reason, and freeze from an outcome clause."""
    dec_m = re.search(
        r"\b(approve|hold|decline)(?:\s+it)?(?:\s+for\s+the\s+analysts)?\b",
        clause,
        re.IGNORECASE,
    )
    if not dec_m:
        return None
    decision = _DECISION_MAP[dec_m.group(1).lower()]

    reason_m = re.search(
        r"\b(?:as\s+(?:an?\s+)?(account takeover|mule activity|social engineering scam|"
        r"card testing|dormant reactivation)|with\s+(no fraud reason))\b",
        clause,
        re.IGNORECASE,
    )
    if not reason_m:
        return None
    reason_key = (reason_m.group(1) or reason_m.group(2)).lower()
    reason = _REASON_MAP[reason_key]

    freeze = bool(re.search(r"\bfreeze\s+the\s+account\b", clause, re.IGNORECASE))
    if freeze and decision != "DECLINE":
        raise RuleCompilationError("Freeze is only allowed on DECLINE rules")

    return decision, reason, freeze


def extract_rule_parts(raw_text: str) -> ExtractedRuleParts:
    """Split a spoken rule text into condition text and parsed outcome fields."""
    if not raw_text or not raw_text.strip():
        raise RuleCompilationError("Empty rule text")

    masked, strings = mask_quoted_strings(raw_text.strip())
    without_stop, stop = _extract_stop(masked)
    without_stop = without_stop.strip().rstrip(".").strip()

    # Pattern 1: Outcome first: "<outcome> when/if <condition>"
    # Look for outcome near the beginning before "when" or "if"
    outcome_first_re = re.compile(
        r"^(.+?)\s+\b(when|if)\b\s+(.+)$",
        re.IGNORECASE,
    )
    # Pattern 2: Condition first: "(If|When) <condition>, (then )?<outcome>"
    cond_first_re = re.compile(
        r"^(?:(?:if|when)\s+)?(.+)(?:,\s*(?:then\s+)?|\.\s*(?:then\s+)?|\s+then\s+)"
        r"((?:approve|hold|decline)\b.+)$",
        re.IGNORECASE,
    )

    # Check if the rule starts with an outcome verb
    starts_with_outcome = bool(
        re.match(r"^(?:then\s+)?(?:approve|hold|decline)\b", without_stop, re.IGNORECASE)
    )

    if starts_with_outcome:
        m = outcome_first_re.match(without_stop)
        if not m:
            raise RuleCompilationError("Outcome-first rule missing condition after when/if")
        outcome_clause, _, cond_text = m.group(1), m.group(2), m.group(3)
        parsed = _parse_outcome_clause(outcome_clause)
        if parsed is None:
            raise RuleCompilationError(f"Could not parse outcome: {outcome_clause!r}")
        decision, reason, freeze = parsed
    else:
        m = cond_first_re.match(without_stop)
        if not m:
            raise RuleCompilationError("Could not split condition and outcome")
        cond_text, outcome_clause = m.group(1), m.group(2)
        parsed = _parse_outcome_clause(outcome_clause)
        if parsed is None:
            raise RuleCompilationError(f"Could not parse outcome: {outcome_clause!r}")
        decision, reason, freeze = parsed

    cond_text = cond_text.strip()
    cond_text = re.sub(r"^(?:if|when)\s+", "", cond_text, flags=re.IGNORECASE).strip()
    cond_text = cond_text.rstrip(".,;").strip()
    if not cond_text:
        raise RuleCompilationError("Empty condition in rule text")

    return ExtractedRuleParts(
        condition_text=cond_text,
        decision=decision,
        reason=reason,
        freeze=freeze,
        stop=stop,
        strings=strings,
    )
