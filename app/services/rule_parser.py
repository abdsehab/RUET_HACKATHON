"""Deterministic recursive-descent parser for Night Watch spoken conditions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.core.constants import ALL_KEYWORD_TABLE, MAX_RULE_NESTING_DEPTH
from app.core.exceptions import RuleCompilationError
from app.models.rules import (
    AllCondition,
    AnyCondition,
    ConditionNode,
    LeafCondition,
    NotCondition,
)

# ---------------------------------------------------------------------------
# Enum and plain-name dictionaries (Rule Language §1.7 & §2)
# ---------------------------------------------------------------------------

_EVENT_TYPE_PHRASES: dict[str, str] = {
    "login": "LOGIN",
    "device change": "DEVICE_CHANGE",
    "sim swap": "SIM_SWAP",
    "password reset": "PASSWORD_RESET",
    "beneficiary add": "BENEFICIARY_ADD",
    "adding a beneficiary": "BENEFICIARY_ADD",
    "transfer": "TRANSFER",
    "mfs cash-out": "MFS_CASHOUT",
    "mfs cashout": "MFS_CASHOUT",
    "mfs cash out": "MFS_CASHOUT",
    "card payment": "CARD_TXN",
    "card transaction": "CARD_TXN",
    "bill payment": "BILL_PAY",
    "salary credit": "SALARY_CREDIT",
    "incoming remittance": "REMITTANCE_IN",
    "remittance": "REMITTANCE_IN",
    "analyst verdict": "ANALYST_VERDICT",
}

_SEGMENT_PHRASES: dict[str, str] = {
    "student": "STUDENT",
    "students": "STUDENT",
    "salaried": "SALARIED",
    "business": "BUSINESS",
    "elderly": "ELDERLY",
    "expat family": "EXPAT_FAMILY",
    "expat_family": "EXPAT_FAMILY",
    "expatriate family": "EXPAT_FAMILY",
    "general": "GENERAL",
}

_RAIL_PHRASES: dict[str, str] = {
    "npsb": "NPSB",
    "beftn": "BEFTN",
    "rtgs": "RTGS",
    "internal": "INTERNAL",
    "internal transfer": "INTERNAL",
}

_ENTRY_MODE_PHRASES: dict[str, str] = {
    "online": "ONLINE",
    "pos": "POS",
    "point of sale": "POS",
    "a point of sale": "POS",
}

_VERDICT_PHRASES: dict[str, str] = {
    "fraud": "FRAUD",
    "legit": "LEGIT",
    "legitimate": "LEGIT",
}

_AGE_BAND_VALUES: frozenset[str] = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})

_NUMBER_WORDS: dict[str, int] = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
}


@dataclass
class _PrepContext:
    strings: list[str]
    parens: list[str]
    lists: list[list[Any]]


def _resolve_enum_or_scalar(raw_token: str, ctx: _PrepContext, fact_hint: str | None = None) -> Any:
    """Resolve a literal value token (string placeholder, int, bool, null, or enum)."""
    t = raw_token.strip().rstrip(".,;").strip()

    # Explicit type wrapper from §1.7: "the number 1", "the string __STR_0__", "the boolean true"
    m_num_wrap = re.match(r"^the\s+number\s+(-?\d+)$", t, re.IGNORECASE)
    if m_num_wrap:
        return int(m_num_wrap.group(1))

    m_str_wrap = re.match(r"^the\s+string\s+__STR_(\d+)__$", t, re.IGNORECASE)
    if m_str_wrap:
        return ctx.strings[int(m_str_wrap.group(1))]

    m_bool_wrap = re.match(r"^the\s+boolean\s+(true|false)$", t, re.IGNORECASE)
    if m_bool_wrap:
        return m_bool_wrap.group(1).lower() == "true"

    m_str = re.match(r"^__STR_(\d+)__$", t)
    if m_str:
        return ctx.strings[int(m_str.group(1))]

    # Clean optional trailing unit like Taka / minutes
    t_num = re.sub(r"\s+(?:taka|bdt|minutes?|mins?|days?|times?)$", "", t, flags=re.IGNORECASE).strip()
    if re.match(r"^-?\d+$", t_num):
        return int(t_num)

    tl = t.lower()
    if tl == "true":
        return True
    if tl == "false":
        return False
    if tl == "null":
        return None

    # Age bands
    if t in _AGE_BAND_VALUES:
        return t
    if re.match(r"^(?:aged\s+)?60\s+or\s+more$", tl) or tl == "60+":
        return "60+"
    m_ab = re.match(r"^(?:aged\s+)?(18|26|36|46)\s+to\s+(25|35|45|59)$", tl)
    if m_ab:
        return f"{m_ab.group(1)}-{m_ab.group(2)}"

    # Enum matching (respecting fact_hint when available, or checking all enum maps)
    tl_clean = re.sub(r"^(?:a|an|the)\s+", "", tl).strip()
    if fact_hint == "event.type" or fact_hint is None:
        if tl_clean in _EVENT_TYPE_PHRASES:
            return _EVENT_TYPE_PHRASES[tl_clean]
    if fact_hint == "event.customer.segment" or fact_hint is None:
        if tl_clean in _SEGMENT_PHRASES:
            return _SEGMENT_PHRASES[tl_clean]
    if fact_hint == "event.rail" or fact_hint is None:
        if tl_clean in _RAIL_PHRASES:
            return _RAIL_PHRASES[tl_clean]
    if fact_hint == "event.entry_mode" or fact_hint is None:
        if tl_clean in _ENTRY_MODE_PHRASES:
            return _ENTRY_MODE_PHRASES[tl_clean]
    if fact_hint == "event.verdict" or fact_hint is None:
        if tl_clean in _VERDICT_PHRASES:
            return _VERDICT_PHRASES[tl_clean]

    # Exact uppercase enum literal written bare (e.g. RTGS, NPSB, ONLINE, FRAUD)
    if t in {
        "LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD",
        "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
        "REMITTANCE_IN", "ANALYST_VERDICT",
        "STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL",
        "NPSB", "BEFTN", "RTGS", "INTERNAL",
        "ONLINE", "POS",
        "FRAUD", "LEGIT",
    }:
        return t

    raise RuleCompilationError(f"Unrecognized rule value: {raw_token!r}")


def _try_consume_list_item(s: str, pos: int, ctx: _PrepContext) -> tuple[Any, int] | None:
    """Try to parse one list element starting at s[pos:]. Returns (value, new_pos)."""
    n = len(s)
    while pos < n and s[pos].isspace():
        pos += 1
    if pos >= n:
        return None

    rest = s[pos:]

    # __STR_k__ or typed wrappers
    for pat in (
        r"the\s+string\s+__STR_(\d+)__",
        r"the\s+number\s+(-?\d+)",
        r"the\s+boolean\s+(true|false)\b",
        r"__STR_(\d+)__",
    ):
        m = re.match(pat, rest, re.IGNORECASE)
        if m:
            val = _resolve_enum_or_scalar(m.group(0), ctx)
            return val, pos + m.end()

    # Number
    m = re.match(r"-?\d+\b", rest)
    if m:
        return int(m.group(0)), pos + m.end()

    # Age bands
    m = re.match(r"(?:60\+|46-59|36-45|26-35|18-25)(?=\s|,|;|$)", rest)
    if m:
        return m.group(0), pos + m.end()

    # Booleans / null
    m = re.match(r"\b(true|false|null)\b", rest, re.IGNORECASE)
    if m:
        return _resolve_enum_or_scalar(m.group(1), ctx), pos + m.end()

    # Multi-word or single-word enums (longest first)
    enum_candidates = sorted(
        list(_EVENT_TYPE_PHRASES.keys())
        + list(_SEGMENT_PHRASES.keys())
        + list(_RAIL_PHRASES.keys())
        + list(_ENTRY_MODE_PHRASES.keys())
        + list(_VERDICT_PHRASES.keys())
        + [
            "LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD",
            "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
            "REMITTANCE_IN", "ANALYST_VERDICT",
            "STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL",
            "NPSB", "BEFTN", "RTGS", "INTERNAL", "ONLINE", "POS", "FRAUD", "LEGIT",
        ],
        key=len,
        reverse=True,
    )
    for cand in enum_candidates:
        pat = r"(?:(?:a|an)\s+)?" + re.escape(cand) + r"(?=\s|,|;|$)"
        m = re.match(pat, rest, re.IGNORECASE)
        if m:
            # Make sure it's not the start of a longer clause like "transfer to a payee"
            after = rest[m.end() :].lstrip()
            if re.match(r"^(?:to\b|from\b|of\b|in\b|by\b|with\b|was\b|is\b)", after, re.IGNORECASE):
                continue
            return _resolve_enum_or_scalar(cand, ctx), pos + m.end()

    return None


def _extract_lists(text: str, ctx: _PrepContext) -> str:
    """Find list expressions after list operators and replace them with __LIST_k__."""
    list_intro = re.compile(
        r"\b((?:is|are)\s+(?:one|none)\s+of(?:\s+these)?|"
        r"contains\s+any\s+of(?:\s+these)?(?:,?\s*ignoring\s+case)?)"
        r"(?:\s*:|\s+)",
        re.IGNORECASE,
    )
    out: list[str] = []
    pos = 0
    while True:
        m = list_intro.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        intro_text = m.group(1).replace(", ignoring case", " ignoring case")
        out.append(text[pos : m.start()] + intro_text + (": " if ":" in m.group(0) else " "))
        cur = m.end()
        # Check empty list phrase
        m_empty = re.match(
            r"an?\s+empty\s+list\s+of\s+values(?:\s*,?\s*which\s+is\s+(?:never|always)\s+true)?",
            text[cur:],
            re.IGNORECASE,
        )
        if m_empty:
            idx = len(ctx.lists)
            ctx.lists.append([])
            out.append(f"__LIST_{idx}__")
            pos = cur + m_empty.end()
            continue

        items: list[Any] = []
        first = _try_consume_list_item(text, cur, ctx)
        if first is None:
            raise RuleCompilationError(f"Expected list item after {m.group(1)!r}")
        items.append(first[0])
        cur = first[1]

        while True:
            # Check separator followed by another valid list item
            sep_m = re.match(r"\s*(?:,\s*(?:and|or)\s+|,\s*|\s+(?:and|or)\s+)", text[cur:], re.IGNORECASE)
            if not sep_m:
                break
            nxt = _try_consume_list_item(text, cur + sep_m.end(), ctx)
            if nxt is None:
                break
            items.append(nxt[0])
            cur = nxt[1]

        idx = len(ctx.lists)
        ctx.lists.append(items)
        out.append(f"__LIST_{idx}__")
        pos = cur

    return "".join(out)


def _collapse_parens(text: str, ctx: _PrepContext) -> str:
    """Replace (...) clarifying parentheticals with __PAREN_k__."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "(":
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                j += 1
            if depth != 0:
                raise RuleCompilationError("Unmatched '(' in rule text")
            inner = text[i + 1 : j - 1].strip()
            idx = len(ctx.parens)
            ctx.parens.append(inner)
            out.append(f"__PAREN_{idx}__")
            i = j
        elif text[i] == ")":
            raise RuleCompilationError("Unmatched ')' in rule text")
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _protect_atomic_phrases(text: str) -> str:
    """Protect 'or'/'and' inside atomic operator/fact phrases before boolean splitting."""
    # Empty groups
    text = re.sub(
        r"\ball\s+of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+(?:are|is)\s+met)?(?:\s*,?\s*which\s+is\s+always\s+true)?",
        "__EMPTY_ALL__",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(?:any|one|any\s+one)\s+of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+(?:are|is)\s+met)?(?:\s*,?\s*which\s+is\s+never\s+true)?",
        "__EMPTY_ANY__",
        text,
        flags=re.IGNORECASE,
    )

    # Protect age band "aged 60 or more" before numeric "X or more"
    text = re.sub(r"\baged\s+60\s+or\s+more\b", "__AGE_BAND_60PLUS__", text, flags=re.IGNORECASE)

    # Protect "is missing or null"
    text = re.sub(r"\b(?:is|are)\s+missing\s+or\s+null\b", "__OP_IS_MISSING__", text, flags=re.IGNORECASE)

    # Protect "X [unit] or more" and "X [unit] or less"
    text = re.sub(
        r"(-?\d+)\s+(?:(taka|bdt)\s+)?(?:(minutes?|mins?)\s+(?:ago\s+)?)?(?:(days?)\s+(?:ago\s+)?)?or\s+more\b",
        lambda m: f"__NUMOP_GTE_{m.group(1)}__"
        + (f" {m.group(2)}" if m.group(2) else "")
        + (f" {m.group(3)} ago" if m.group(3) else "")
        + (f" {m.group(4)} ago" if m.group(4) else ""),
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(-?\d+)\s+(?:(taka|bdt)\s+)?(?:(minutes?|mins?)\s+(?:ago\s+)?)?(?:(days?)\s+(?:ago\s+)?)?or\s+less\b",
        lambda m: f"__NUMOP_LTE_{m.group(1)}__"
        + (f" {m.group(2)}" if m.group(2) else "")
        + (f" {m.group(3)} ago" if m.group(3) else "")
        + (f" {m.group(4)} ago" if m.group(4) else ""),
        text,
        flags=re.IGNORECASE,
    )

    # Protect multi-event phrases containing 'or'
    text = re.sub(
        r"\btransfers\s+or\s+MFS\s+cash-?outs\b",
        "__TRANSFERS_OR_CASHOUTS__",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\btransfers\s+or\s+logins\b",
        "__TRANSFERS_OR_LOGINS__",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\blogins\s+or\s+transfers\b",
        "__LOGINS_OR_TRANSFERS__",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\bcity\s+or\s+district\b", "__CITY_OR_DISTRICT__", text, flags=re.IGNORECASE)
    text = re.sub(r"\bmissing\s+or\s+null\b", "__MISSING_OR_NULL__", text, flags=re.IGNORECASE)
    text = re.sub(r"\babsent\s+or\s+null\b", "__MISSING_OR_NULL__", text, flags=re.IGNORECASE)
    text = re.sub(r"\bbank\s+or\s+another\b", "__BANK_OR_ANOTHER__", text, flags=re.IGNORECASE)
    return text


# ---------------------------------------------------------------------------
# Boolean structure tokenizer & recursive descent parser
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Tok:
    kind: str  # NOT, BOTH, EITHER, ALL_COLON, ANY_COLON, AND, OR, COMMA, SEMI, EMPTY_ALL, EMPTY_ANY, LEAF
    text: str = ""
    count: int | None = None


_STRUCT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMPTY_ALL", re.compile(r"^__EMPTY_ALL__\b")),
    ("EMPTY_ANY", re.compile(r"^__EMPTY_ANY__\b")),
    ("NOT", re.compile(r"^it\s+is\s+not\s+the\s+case\s+that\b", re.IGNORECASE)),
    (
        "ALL_COLON",
        re.compile(
            r"^(?:all\s+of\s+(?:these|the\s+following)(?:\s+conditions)?(?:\s+are\s+(?:met|true))?|"
            r"both\s+of\s+these(?:\s+are\s+true)?|"
            r"(?:(?:two|three|four|five|six|seven|eight|\d+)\s+things(?:\s+come\s+together|\s+hold|\s+are\s+true)?)):",
            re.IGNORECASE,
        ),
    ),
    (
        "ANY_COLON",
        re.compile(
            r"^(?:(?:any(?:\s+one)?|at\s+least\s+one|one|either)\s+of\s+(?:these|the\s+following)"
            r"(?:\s+conditions)?(?:\s+(?:is|are)\s+(?:met|true))?):",
            re.IGNORECASE,
        ),
    ),
    ("BOTH", re.compile(r"^both\b(?!\s+ends)", re.IGNORECASE)),
    ("EITHER", re.compile(r"^either\b", re.IGNORECASE)),
    (
        "AND",
        re.compile(
            r"^(?:[,;]\s*)?(?:and\s+(?:on\s+top\s+of\s+(?:both|all)\s+of\s+those\s+|also\s+|in\s+addition\s+)?|"
            r"on\s+top\s+of\s+(?:both|all)\s+of\s+those\s+)",
            re.IGNORECASE,
        ),
    ),
    ("OR", re.compile(r"^(?:[,;]\s*)?or\b", re.IGNORECASE)),
    ("SEMI", re.compile(r"^;")),
    ("COMMA", re.compile(r"^,")),
]


def _tokenize_structure(text: str) -> list[_Tok]:
    """Tokenize condition string into structural tokens and leaf text spans."""
    tokens: list[_Tok] = []
    pos = 0
    n = len(text)
    leaf_buf: list[str] = []

    def flush_leaf() -> None:
        raw = "".join(leaf_buf).strip()
        leaf_buf.clear()
        if raw:
            tokens.append(_Tok(kind="LEAF", text=raw))

    while pos < n:
        if text[pos].isspace():
            if leaf_buf and not leaf_buf[-1].endswith(" "):
                leaf_buf.append(" ")
            pos += 1
            continue

        # Match structural tokens: punctuation (COMMA/SEMI) can follow any char; word tokens need boundary
        at_boundary = pos == 0 or text[pos - 1].isspace() or text[pos - 1] in ",;:"
        matched: tuple[str, re.Match[str]] | None = None
        sub = text[pos:]
        for kind, pat in _STRUCT_PATTERNS:
            if not at_boundary and text[pos] not in ",;":
                break
            if not at_boundary and kind not in ("AND", "OR", "COMMA", "SEMI"):
                continue
            m = pat.match(sub)
            if m:
                if kind in ("AND", "OR") and not at_boundary and m.group(0)[0] not in ",;":
                    continue
                matched = (kind, m)
                break

        if matched is not None:
            kind, m = matched
            # Wait: check special case where ", " is just trailing comma inside a phrase before "and" / "or"
            # Actually COMMA token is emitted, and our parser knows how to skip/consume commas!
            flush_leaf()
            count: int | None = None
            if kind == "ALL_COLON":
                m_cnt = re.match(r"^(two|three|four|five|six|seven|eight|\d+)\s+things", m.group(0), re.IGNORECASE)
                if m_cnt:
                    w = m_cnt.group(1).lower()
                    count = int(w) if w.isdigit() else _NUMBER_WORDS.get(w)
            tokens.append(_Tok(kind=kind, text=m.group(0), count=count))
            pos += m.end()
        else:
            leaf_buf.append(text[pos])
            pos += 1

    flush_leaf()
    return tokens


class _StructParser:
    def __init__(self, tokens: list[_Tok], ctx: _PrepContext) -> None:
        self.tokens = tokens
        self.pos = 0
        self.ctx = ctx

    def peek(self, offset: int = 0) -> _Tok | None:
        idx = self.pos + offset
        return self.tokens[idx] if 0 <= idx < len(self.tokens) else None

    def consume(self) -> _Tok:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse_top(self) -> ConditionNode:
        node = self._parse_flat_group()
        if self.pos < len(self.tokens):
            raise RuleCompilationError(f"Unexpected trailing tokens at {self.tokens[self.pos:]}")
        return node

    def _parse_flat_group(self, stop_at: frozenset[str] = frozenset()) -> ConditionNode:
        """Parse a sequence of items joined by AND or OR (never bare mixed)."""
        items: list[ConditionNode] = [self._parse_item()]
        op_kind: str | None = None

        while True:
            tok = self.peek()
            if tok is None or tok.kind in stop_at:
                break
            if tok.kind in ("COMMA", "SEMI"):
                nxt = self.peek(1)
                if nxt is not None and nxt.kind in ("AND", "OR"):
                    self.consume()  # skip comma before AND/OR
                    tok = self.peek()
                    assert tok is not None
                else:
                    break
            if tok.kind in ("AND", "OR"):
                if op_kind is None:
                    op_kind = tok.kind
                elif op_kind != tok.kind:
                    raise RuleCompilationError("Ambiguous bare 'and' and 'or' without explicit grouping")
                self.consume()
                items.append(self._parse_item())
            else:
                break

        if len(items) == 1:
            return items[0]
        if op_kind == "AND":
            return AllCondition(all=items)
        return AnyCondition(any=items)

    def _parse_item(self) -> ConditionNode:
        tok = self.peek()
        if tok is None:
            raise RuleCompilationError("Unexpected end of condition")

        if tok.kind == "EMPTY_ALL":
            self.consume()
            return AllCondition(all=[])

        if tok.kind == "EMPTY_ANY":
            self.consume()
            return AnyCondition(any=[])

        if tok.kind == "NOT":
            self.consume()
            child = self._parse_item()
            return NotCondition(not_=child)

        if tok.kind == "BOTH":
            self.consume()
            left = self._parse_item()
            # Optional comma before AND
            if self.peek() and self.peek().kind == "COMMA":  # type: ignore[union-attr]
                self.consume()
            nxt = self.peek()
            if nxt is None or nxt.kind != "AND":
                raise RuleCompilationError("Expected 'and' inside 'both ... and ...'")
            self.consume()
            right = self._parse_item()
            return AllCondition(all=[left, right])

        if tok.kind == "EITHER":
            self.consume()
            left = self._parse_item()
            if self.peek() and self.peek().kind == "COMMA":  # type: ignore[union-attr]
                self.consume()
            nxt = self.peek()
            if nxt is None or nxt.kind != "OR":
                raise RuleCompilationError("Expected 'or' inside 'either ... or ...'")
            self.consume()
            right = self._parse_item()
            return AnyCondition(any=[left, right])

        if tok.kind in ("ALL_COLON", "ANY_COLON"):
            is_all = tok.kind == "ALL_COLON"
            expected_count = tok.count
            self.consume()
            children: list[ConditionNode] = [self._parse_item()]
            conj = "AND" if is_all else "OR"
            seen_final_conj = False

            while True:
                if expected_count is not None and len(children) >= expected_count:
                    break
                cur = self.peek()
                if cur is None:
                    break
                if cur.kind == "COMMA":
                    nxt = self.peek(1)
                    if nxt is not None and nxt.kind == conj and not seen_final_conj:
                        self.consume()  # comma
                        self.consume()  # conj
                        seen_final_conj = True
                        children.append(self._parse_item())
                    elif nxt is not None and nxt.kind in ("AND", "OR"):
                        # Outer combinator after this colon group!
                        break
                    else:
                        self.consume()  # comma between items
                        children.append(self._parse_item())
                elif cur.kind == "SEMI":
                    nxt = self.peek(1)
                    if nxt is not None and nxt.kind == conj and not seen_final_conj:
                        self.consume()
                        self.consume()
                        seen_final_conj = True
                        children.append(self._parse_item())
                    elif nxt is not None and nxt.kind in ("AND", "OR"):
                        break
                    else:
                        self.consume()
                        children.append(self._parse_item())
                elif cur.kind == conj and not seen_final_conj:
                    self.consume()
                    seen_final_conj = True
                    children.append(self._parse_item())
                else:
                    break

            return AllCondition(all=children) if is_all else AnyCondition(any=children)

        if tok.kind == "LEAF":
            self.consume()
            return parse_leaf_clause(tok.text, self.ctx)

        raise RuleCompilationError(f"Unexpected token in condition: {tok}")


# ---------------------------------------------------------------------------
# Leaf clause -> LeafCondition (all 94 keywords + unknown missing facts)
# ---------------------------------------------------------------------------

def _restore_parens(s: str, ctx: _PrepContext) -> str:
    return re.sub(r"__PAREN_(\d+)__", lambda m: f"({ctx.parens[int(m.group(1))]})", s)


def _extract_embedded_num_op(clause: str) -> tuple[str, str, int] | None:
    """Extract __NUMOP_GTE_N__ / __NUMOP_LTE_N__ or 'more than N' / 'less than N' / 'at least N' / 'at most N'."""
    for pat, op in (
        (r"__NUMOP_GTE_(-?\d+)__", "gte"),
        (r"__NUMOP_LTE_(-?\d+)__", "lte"),
        (r"\bat\s+least\s+(-?\d+)\b", "gte"),
        (r"\bat\s+most\s+(-?\d+)\b", "lte"),
        (r"\bmore\s+than\s+(-?\d+)\b", "gt"),
        (r"\bless\s+than\s+(-?\d+)\b", "lt"),
        (r"\bno\s+more\s+than\s+(-?\d+)\b", "lte"),
    ):
        m = re.search(pat, clause, re.IGNORECASE)
        if m:
            return op, clause[: m.start()] + " " + clause[m.end() :], int(m.group(1))
    return None


def _match_historical_feature_subject(subj: str) -> str:
    """Map a natural-language historical feature subject phrase to its f.* keyword (or __unknown__ if unsupported window)."""
    s = subj.lower()
    # Extract window N minutes
    m_win = re.search(r"(?:in|over)\s+(?:the\s+)?(?:last|past)?\s*(\d+)\s+minutes?(?:\s+before\s+this(?:\s+(?:one|event))?)?", s)
    if not m_win:
        m_win = re.search(r"(\d+)\s+minutes?\s+before\s+this", s)
    win = int(m_win.group(1)) if m_win else None

    inclusive = any(
        kw in s
        for kw in (
            "including this",
            "including the current",
            "this event also counts",
            "current event also counts",
            "also counting this",
        )
    )

    # 1. Latest values (no time window)
    if "memo" in s:
        if "cash-out" in s or "cashout" in s or "__transfers_or_cashouts__" in s or "outgoing" in s:
            return "f.last_out_memo"
        return "f.last_memo"

    if "reset method" in s or ("method" in s and "password reset" in s):
        return "f.last_reset_method"

    if ("new device" in s or "device after the change" in s) and ("latest" in s or "last" in s or "earlier" in s or "device change" in s):
        return "f.new_device"

    # 2. Mins since ... (also matches "latest SIM swap", "latest password reset", etc. when "minutes ago" was consumed by infix operator)
    if ("minutes" in s and ("since" in s or "ago" in s or "passed" in s)) or "latest" in s:
        if "sim swap" in s or "sim card" in s or ("sim" in s and "swap" in s):
            return "f.mins_since_sim_swap"
        if "device change" in s or "moved the account" in s or ("device" in s and "change" in s):
            return "f.mins_since_device_change"
        if ("password" in s and "reset" in s) or ("reset" in s and "method" not in s):
            return "f.mins_since_reset"
        if "failed" in s and ("login" in s or "log in" in s):
            return "f.mins_since_fail"
        if ("successful" in s or "worked" in s or "succeeded" in s or "logged in" in s) and (
            "login" in s or "log in" in s or "logged in" in s
        ):
            return "f.mins_since_login"
        if "outgoing payment" in s or "outgoing" in s:
            return "f.mins_since_out"
        if "beneficiary" in s:
            return "counterparty.mins_since_beneficiary_add"

    # 3. Distinct counts
    if "different" in s or "distinct" in s or "unique" in s:
        if "agent" in s and ("mfs" in s or "cash-out" in s or "cashout" in s):
            return "f.agents_90m" if win == 90 else f"__unknown_f_agents_{win}m__"
        if ("customer" in s or "people" in s or "person" in s) and (
            "same device" in s or "of the device" in s or "on the device" in s
        ):
            return "f.dev_people_60m" if win == 60 else f"__unknown_f_dev_people_{win}m__"
        if "device" in s and ("same customer" in s or "login" in s or "log in" in s):
            return "f.devices_60m" if win == 60 else f"__unknown_f_devices_{win}m__"
        if ("sender" in s or "payer" in s or "account" in s) and ("payee" in s or "counterparty" in s):
            if win == 15:
                return "f.senders_15m"
            if win == 30:
                return "f.cp_senders_30m"
            if win == 60:
                return "f.senders_to_cp_60m" if inclusive else "f.payers_60m"
            return f"__unknown_f_senders_{win}m__"

    # 4. Largest / max
    if "largest" in s or "maximum" in s or "max " in s:
        if "card" in s:
            if win == 120:
                return "f.card_max_120m"
            if win == 30:
                return "f.card_max_30m"
            return f"__unknown_f_card_max_{win}m__"
        if "mfs" in s or "cash-out" in s or "cashout" in s:
            return "f.cash_max_45m" if win == 45 else f"__unknown_f_cash_max_{win}m__"
        if "transfer" in s:
            return "f.tr_max_60m" if win == 60 else f"__unknown_f_tr_max_{win}m__"

    # 5. Sums / total amount
    if "sum" in s or "total amount" in s or "total value" in s:
        if "new" in s or "never paid" in s or "missing or null" in s or "__missing_or_null__" in s:
            return "f.out_new_sum_90m" if win == 90 else f"__unknown_f_out_new_sum_{win}m__"
        if "__transfers_or_logins__" in s or ("login" in s and "transfer" in s):
            return "f.cust_amt_60m" if win == 60 else f"__unknown_f_cust_amt_{win}m__"
        if "outgoing" in s or "mfs" in s or "card" in s or "bill" in s or "transfer" in s:
            if win == 30 and inclusive:
                return "f.out_sum_30m_inc"
            if win in (15, 30, 60, 90):
                return f"f.out_sum_{win}m"
            return f"__unknown_f_out_sum_{win}m__"

    # 6. Counts
    if "outgoing payment" in s or "outgoing" in s:
        if win == 60:
            return "f.out_cnt_60m"
        if win in (10, 15, 20, 25, 30):
            return f"f.out_count_{win}m"
        return f"__unknown_f_out_count_{win}m__"

    if "failed" in s and ("login" in s or "log in" in s):
        if "same device" in s or ("device" in s and "customer" not in s):
            return "f.dev_fail_30m" if win == 30 else f"__unknown_f_dev_fail_{win}m__"
        if win == 25:
            return "f.failed_25m"
        if win in (20, 30, 45, 60):
            return f"f.failed_logins_{win}m"
        return f"__unknown_f_failed_{win}m__"

    if "bill payment" in s or "bills" in s:
        return "f.bills_20m" if win == 20 else f"__unknown_f_bills_{win}m__"

    if "card payment" in s or "card txn" in s or "card transaction" in s:
        if "100" in s or "small" in s:
            return "f.small_card_10m" if win == 10 else f"__unknown_f_small_card_{win}m__"
        if win == 5:
            return "f.card_cnt_5m"
        if win == 10:
            return "f.card_count_10m"
        if win == 15:
            return "f.card_txn_15m"
        if win == 30:
            return "f.card_30m"
        return f"__unknown_f_card_{win}m__"

    if "mfs" in s or "cash-out" in s or "cashout" in s:
        if ("10000" in s or "big" in s or "large" in s) and "device" in s:
            return "f.dev_big_60m" if win == 60 else f"__unknown_f_dev_big_{win}m__"
        if "same customer" in s or "customer" in s:
            return "f.cash_count_60m" if win == 60 else f"__unknown_f_cash_cust_{win}m__"
        if "same account" in s or "account" in s:
            return "f.cashouts_10m" if win == 10 else f"__unknown_f_cashouts_{win}m__"

    if "10000" in s and "device" in s and ("__transfers_or_cashouts__" in s or "transfer" in s):
        return "f.dev_big_60m" if win == 60 else f"__unknown_f_dev_big_{win}m__"

    return "__unknown_feature__"


def _match_fact_subject(subj: str, ctx: _PrepContext) -> str:
    """Resolve a subject phrase (before operator) into a keyword or __unknown__."""
    restored = _restore_parens(subj, ctx)
    s = re.sub(r"\s+", " ", restored).strip().lower()
    s = re.sub(r"^(?:the|a|an)\s+", "", s).strip()

    # Check if it's a historical feature first (has time window or latest/earlier/mins since/different)
    if (
        re.search(r"\b\d+\s+minutes?\b", s)
        or "minutes" in s
        or "earlier" in s
        or "latest" in s
        or "last memo" in s
        or "last outgoing" in s
        or "last password reset" in s
        or "different" in s
        or "distinct" in s
        or "largest" in s
    ):
        # Watch out for counterparty.mins_since_beneficiary_add / counterparty.first_seen_days / counterparty.is_new
        if "beneficiary" in s and ("added" in s or "add" in s):
            return "counterparty.mins_since_beneficiary_add"
        if "first paid" in s and "days" in s:
            return "counterparty.first_seen_days"
        if "never paid" in s and "minutes" not in s:
            return "counterparty.is_new"
        feat = _match_historical_feature_subject(s)
        if feat != "__unknown_feature__":
            return feat

    # Built-in facts
    if "available balance" in s or "account balance" in s or "could still spend" in s or "balance just before" in s:
        return "account.balance"
    if ("hour" in s and ("dhaka" in s or "clock" in s or "day" in s or "event" in s or "transaction" in s)) or s == "hour":
        return "txn.hour"
    if "geo_is_home" in s or (
        ("home" in s or "usual" in s)
        and ("whether" in s or "matches" in s or "same as" in s or "is customer" in s or "made at" in s or "done at" in s)
        and ("city" in s or "district" in s or "geo" in s or "location" in s)
    ):
        return "txn.geo_is_home"
    if ("percent" in s or "percentage" in s or "pct" in s) and ("monthly" in s or "average outgoing" in s):
        return "txn.amount_pct_of_monthly_avg"
    if "payee is new" in s or "whether the payee is new" in s or "never paid this payee" in s or "never paid before" in s:
        return "counterparty.is_new"
    if ("first paid" in s and "days" in s) or "first_seen_days" in s:
        return "counterparty.first_seen_days"
    if "confirmed" in s and "fraudster" in s:
        return "counterparty.confirmed_fraud"
    if "beneficiary" in s and ("minutes" in s or "since" in s):
        return "counterparty.mins_since_beneficiary_add"

    # Event fields (event.*)
    if "event type" in s or "type of event" in s or "type of this event" in s:
        return "event.type"
    if "average monthly outgoing" in s or "avg monthly" in s or "monthly average outgoing" in s:
        return "event.customer.avg_monthly_out"
    if "amount" in s:
        return "event.amount"
    if "account_age" in s or "account was opened" in s or "account age" in s or "days old the account" in s:
        return "event.customer.account_age_days"
    if "last_active" in s or "last active" in s or "last activity" in s or "inactive" in s:
        return "event.customer.last_active_days"
    if "home" in s and ("city" in s or "district" in s or "geo" in s or "location" in s or "__city_or_district__" in s):
        return "event.customer.home_geo"
    if "segment" in s:
        return "event.customer.segment"
    if "age band" in s or "age_band" in s:
        return "event.customer.age_band"
    if "customer id" in s or s == "customer":
        return "event.customer.id"
    if "payee's account" in s or "payee account" in s or "counterparty account" in s or "counterparty's account" in s:
        return "event.counterparty.account_id"
    if "payee's bank" in s or "payee bank" in s or "counterparty bank" in s:
        return "event.counterparty.bank"
    if "payee's name" in s or "payee name" in s or "counterparty name" in s:
        return "event.counterparty.name"
    if "first paid" in s or "first_seen" in s:
        return "event.counterparty.first_seen"
    if "saved payee's account" in s or "beneficiary account" in s or "beneficiary's account" in s:
        return "event.beneficiary.account_id"
    if "saved payee's bank" in s or "beneficiary bank" in s or "beneficiary's bank" in s:
        return "event.beneficiary.bank"
    if "saved payee's name" in s or "beneficiary name" in s or "beneficiary's name" in s:
        return "event.beneficiary.name"
    if "merchant's category" in s or "merchant category" in s or "what the merchant sells" in s:
        return "event.merchant.category"
    if "merchant's country" in s or "merchant country" in s:
        return "event.merchant.country"
    if "merchant" in s:
        return "event.merchant.id"
    if "entry mode" in s or "how the card was used" in s:
        return "event.entry_mode"
    if "card" in s:
        return "event.card_id"
    if "agent" in s:
        return "event.agent_id"
    if "biller" in s or "kind of bill" in s:
        return "event.biller_category"
    if "source country" in s or "remittance came from" in s:
        return "event.source_country"
    if "who paid the salary" in s or "salary source" in s or s == "source":
        return "event.source"
    if "whether the login" in s or "login worked" in s or "login succeeded" in s:
        return "event.success"
    if "old device" in s or "device before the change" in s:
        return "event.old_device_id"
    if "new device" in s or "device after the change" in s:
        return "event.new_device_id"
    if "reset method" in s or "how the password was reset" in s or "password reset method" in s:
        return "event.method"
    if "device" in s:
        return "event.device_id"
    if "rail" in s:
        return "event.rail"
    if "memo" in s:
        return "event.memo"
    if "ref_seq" in s or "referenced seq" in s or "seq of the earlier event" in s:
        return "event.ref_seq"
    if "verdict" in s:
        return "event.verdict"
    if "where this event was made" in s or "city" in s or "district" in s or "__city_or_district__" in s or "location" in s or "geo" in s:
        return "event.geo"
    if "account id" in s or "own account" in s or "account" in s:
        return "event.account_id"

    # Rule Language §1.5 / §1.6 item 5: unknown concept -> missing fact (never fail 422 for unknown keyword!)
    return "__unknown_fact__"


def parse_leaf_clause(clause_raw: str, ctx: _PrepContext) -> LeafCondition:
    """Parse one atomic leaf clause into LeafCondition."""
    clause = re.sub(r"\s+", " ", clause_raw).strip().rstrip(".,;").strip()
    if not clause:
        raise RuleCompilationError("Empty leaf condition")

    # 1. Special shorthands first!
    # "aged 60 or more" (__AGE_BAND_60PLUS__)
    if re.search(r"__AGE_BAND_60PLUS__", clause):
        return LeafCondition(fact="event.customer.age_band", op="eq", value="60+")

    # "it's a transfer to a payee they/this customer has/have never paid before"
    if re.search(
        r"(?:transfer\s+to\s+a\s+payee\s+(?:they|this\s+customer|the\s+customer)\s+(?:has|have)\s+never\s+paid\s+before|"
        r"(?:the\s+)?payee\s+is\s+new\b(?!\s+equals))",
        clause,
        re.IGNORECASE,
    ):
        return LeafCondition(fact="counterparty.is_new", op="eq", value=True)

    # Event type shorthand: "it is/it's/this is/the event is a <event_type>"
    m_evt = re.match(
        r"^(?:it(?:'s|\s+is)|this(?:\s+event)?\s+is|the\s+event\s+is)\s+(?:a|an)\s+(.+)$",
        clause,
        re.IGNORECASE,
    )
    if m_evt:
        cand = m_evt.group(1).strip().lower()
        if cand in _EVENT_TYPE_PHRASES:
            return LeafCondition(fact="event.type", op="eq", value=_EVENT_TYPE_PHRASES[cand])
        if cand == "internal transfer":
            return LeafCondition(fact="event.rail", op="eq", value="INTERNAL")

    # Rail shorthand: "sent by RTGS" / "via NPSB" / "over BEFTN"
    m_rail = re.match(
        r"^(?:(?:it(?:'s|\s+is)|the\s+transfer\s+is)\s+)?(?:sent\s+)?(?:by|via|over)\s+(npsb|beftn|rtgs|internal)\b$",
        clause,
        re.IGNORECASE,
    )
    if m_rail:
        return LeafCondition(fact="event.rail", op="eq", value=m_rail.group(1).upper())

    # Segment shorthand: "the customer is elderly" / "elderly customer"
    m_seg = re.match(
        r"^(?:the\s+)?customer(?:'s\s+segment)?\s+is\s+(student|salaried|business|elderly|expat\s+family|general)$",
        clause,
        re.IGNORECASE,
    )
    if m_seg:
        return LeafCondition(fact="event.customer.segment", op="eq", value=_SEGMENT_PHRASES[m_seg.group(1).lower()])

    # Entry mode shorthand: "card was used online" / "at a point of sale"
    if re.match(r"^(?:the\s+card\s+(?:was\s+)?used|it\s+is)\s+online$", clause, re.IGNORECASE):
        return LeafCondition(fact="event.entry_mode", op="eq", value="ONLINE")
    if re.match(r"^(?:the\s+card\s+(?:was\s+)?used\s+)?at\s+a\s+point\s+of\s+sale$", clause, re.IGNORECASE):
        return LeafCondition(fact="event.entry_mode", op="eq", value="POS")

    # Login success shorthand
    if re.match(r"^(?:the\s+)?login\s+(?:worked|succeeded)$", clause, re.IGNORECASE):
        return LeafCondition(fact="event.success", op="eq", value=True)
    if re.match(r"^(?:the\s+)?login\s+(?:failed|did\s+not\s+(?:work|succeed))$", clause, re.IGNORECASE):
        return LeafCondition(fact="event.success", op="eq", value=False)

    # Geo is home shorthand
    if re.match(
        r"^(?:the\s+)?(?:event|transaction|payment)\s+(?:was\s+)?(?:made|done)\s+(?:at|from|in)\s+"
        r"(?:the\s+)?customer's\s+(?:home|usual)\s+(?:city|district|__CITY_OR_DISTRICT__|location|geo)$",
        clause,
        re.IGNORECASE,
    ):
        return LeafCondition(fact="txn.geo_is_home", op="eq", value=True)

    # Confirmed fraudster shorthand
    if re.match(
        r"^(?:the\s+)?(?:bank's\s+)?analysts\s+(?:have\s+)?confirmed\s+(?:this|the)\s+payee\s+as\s+a\s+fraudster$",
        clause,
        re.IGNORECASE,
    ) or re.match(r"^(?:the\s+)?payee\s+is\s+(?:a\s+)?confirmed\s+fraud(?:ster)?$", clause, re.IGNORECASE):
        return LeafCondition(fact="counterparty.confirmed_fraud", op="eq", value=True)

    # 2. Check is_missing
    if "__OP_IS_MISSING__" in clause:
        subj = clause.replace("__OP_IS_MISSING__", "").strip()
        fact = _match_fact_subject(subj, ctx)
        return LeafCondition(fact=fact, op="is_missing", value=None)

    # 3. Check list operators: is one of / is none of / contains any of
    m_list = re.search(
        r"\b(is\s+one\s+of(?:\s+these)?|are\s+one\s+of(?:\s+these)?|"
        r"is\s+none\s+of(?:\s+these)?|are\s+none\s+of(?:\s+these)?|"
        r"contains\s+any\s+of(?:\s+these)?(?:,?\s*ignoring\s+case)?)\s*:?\s*__LIST_(\d+)__\s*$",
        clause,
        re.IGNORECASE,
    )
    if m_list:
        op_phrase = m_list.group(1).lower()
        list_idx = int(m_list.group(2))
        subj = clause[: m_list.start()].strip()
        fact = _match_fact_subject(subj, ctx)
        if "none of" in op_phrase:
            op = "not_in"
        elif "one of" in op_phrase:
            op = "in"
        else:
            op = "contains_any"
        return LeafCondition(fact=fact, op=op, value=ctx.lists[list_idx])

    # 4. Standard infix operators: is not equal to / is something other than / is equal to / equals / comparisons
    infix_patterns: list[tuple[str, str]] = [
        (r"\b(?:is\s+not\s+equal\s+to|is\s+something\s+other\s+than|does\s+not\s+equal|not\s+equal\s+to)\b", "neq"),
        (r"\b(?:is\s+equal\s+to|equals)\b", "eq"),
        (r"\b(?:is|was)\s+__NUMOP_GTE_(-?\d+)__(?:\s+(?:taka|bdt|minutes?(?:\s+ago)?|days?(?:\s+ago)?))?\b", "gte"),
        (r"\b(?:is|was)\s+__NUMOP_LTE_(-?\d+)__(?:\s+(?:taka|bdt|minutes?(?:\s+ago)?|days?(?:\s+ago)?))?\b", "lte"),
        (r"\b(?:is|was)\s+at\s+least\s+(-?\d+)(?:\s+(?:taka|bdt|minutes?(?:\s+ago)?|days?(?:\s+ago)?))?\b", "gte"),
        (r"\b(?:is|was)\s+(?:at\s+most|no\s+more\s+than)\s+(-?\d+)(?:\s+(?:taka|bdt|minutes?(?:\s+ago)?|days?(?:\s+ago)?))?\b", "lte"),
        (r"\b(?:is|was)\s+more\s+than\s+(-?\d+)(?:\s+(?:taka|bdt|minutes?(?:\s+ago)?|days?(?:\s+ago)?))?\b", "gt"),
        (r"\b(?:is|was)\s+less\s+than\s+(-?\d+)(?:\s+(?:taka|bdt|minutes?(?:\s+ago)?|days?(?:\s+ago)?))?\b", "lt"),
    ]
    for pat, op in infix_patterns:
        m_inf = re.search(pat, clause, re.IGNORECASE)
        if m_inf:
            subj = clause[: m_inf.start()].strip()
            fact = _match_fact_subject(subj, ctx)
            if m_inf.lastindex and m_inf.lastindex >= 1:
                val: Any = int(m_inf.group(1))
            else:
                rhs = clause[m_inf.end() :].strip()
                val = _resolve_enum_or_scalar(rhs, ctx, fact_hint=fact)
            return LeafCondition(fact=fact, op=op, value=val)

    # 5. Embedded numeric operator inside action/time clauses (e.g. "was swapped __NUMOP_LTE_60__ minutes ago", "failed to log in __NUMOP_GTE_2__ times in the 45 minutes...")
    emb = _extract_embedded_num_op(clause)
    if emb is not None:
        op, remaining_subj, num_val = emb
        fact = _match_fact_subject(remaining_subj, ctx)
        return LeafCondition(fact=fact, op=op, value=num_val)

    # 6. Plain "is" / "was" equality (e.g. "the rail is RTGS", "the memo is __STR_0__", "the customer is aged 18 to 25")
    m_eq = re.search(r"\b(?:is|was)\b\s+(.+)$", clause, re.IGNORECASE)
    if m_eq:
        subj = clause[: m_eq.start()].strip()
        rhs = m_eq.group(1).strip()
        fact = _match_fact_subject(subj, ctx)
        val = _resolve_enum_or_scalar(rhs, ctx, fact_hint=fact)
        return LeafCondition(fact=fact, op="eq", value=val)

    raise RuleCompilationError(f"Could not parse leaf condition: {clause!r}")


def _check_depth(node: ConditionNode, depth: int = 1) -> None:
    """Verify nesting depth does not exceed MAX_RULE_NESTING_DEPTH (allow reasonable depth)."""
    if depth > MAX_RULE_NESTING_DEPTH + 2:
        raise RuleCompilationError("Condition nesting depth exceeded limit")
    if isinstance(node, AllCondition):
        for c in node.all:
            _check_depth(c, depth + 1)
    elif isinstance(node, AnyCondition):
        for c in node.any:
            _check_depth(c, depth + 1)
    elif isinstance(node, NotCondition):
        _check_depth(node.not_, depth + 1)


def parse_condition_tree(cond_text: str, strings: list[str]) -> ConditionNode:
    """Parse normalized condition text (with __STR_k__ placeholders) into ConditionNode."""
    ctx = _PrepContext(strings=strings, parens=[], lists=[])
    step1 = _collapse_parens(cond_text, ctx)
    step2 = _extract_lists(step1, ctx)
    step3 = _protect_atomic_phrases(step2)
    tokens = _tokenize_structure(step3)
    if not tokens:
        raise RuleCompilationError("Empty condition token stream")
    parser = _StructParser(tokens, ctx)
    ast = parser.parse_top()
    _check_depth(ast)
    return ast


def collect_graded_facts(node: ConditionNode, out: set[str]) -> None:
    """Collect all built-in facts and f.* features referenced in an AST."""
    if isinstance(node, LeafCondition):
        if node.fact in ALL_KEYWORD_TABLE and not node.fact.startswith("event."):
            out.add(node.fact)
    elif isinstance(node, AllCondition):
        for c in node.all:
            collect_graded_facts(c, out)
    elif isinstance(node, AnyCondition):
        for c in node.any:
            collect_graded_facts(c, out)
    elif isinstance(node, NotCondition):
        collect_graded_facts(node.not_, out)
