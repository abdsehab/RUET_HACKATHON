"""Canonical JSON serialization for exact idempotency payload comparison."""

from __future__ import annotations

import json
from typing import Any


def canonical_json(payload: dict[str, Any]) -> str:
    """Serialize a JSON object deterministically for full-payload equality checks."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
