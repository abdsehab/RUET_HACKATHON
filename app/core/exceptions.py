"""Centralized domain and API exceptions for Night Watch."""

from __future__ import annotations


class NightWatchError(Exception):
    """Base exception mapped to official HTTP error status and error code."""

    def __init__(self, status_code: int, error_code: str, detail: str = "") -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail or error_code
        super().__init__(self.detail)


class MalformedJsonError(NightWatchError):
    def __init__(self, detail: str = "Malformed JSON body") -> None:
        super().__init__(400, "MALFORMED_JSON", detail)


class MissingFieldError(NightWatchError):
    def __init__(self, detail: str = "Missing required field") -> None:
        super().__init__(400, "MISSING_FIELD", detail)


class InvalidFieldError(NightWatchError):
    def __init__(self, detail: str = "Invalid field value or type") -> None:
        super().__init__(400, "INVALID_FIELD", detail)


class UnknownTypeError(NightWatchError):
    def __init__(self, detail: str = "Unknown event type") -> None:
        super().__init__(400, "UNKNOWN_TYPE", detail)


class UnknownSessionError(NightWatchError):
    def __init__(self, detail: str = "Unknown session") -> None:
        super().__init__(400, "UNKNOWN_SESSION", detail)


class UnknownAccountError(NightWatchError):
    def __init__(self, detail: str = "Unknown account") -> None:
        super().__init__(400, "UNKNOWN_ACCOUNT", detail)


class PayloadMismatchError(NightWatchError):
    def __init__(self, detail: str = "Payload mismatch for existing seq") -> None:
        super().__init__(409, "PAYLOAD_MISMATCH", detail)


class StaleSeqError(NightWatchError):
    def __init__(self, detail: str = "Sequence already skipped") -> None:
        super().__init__(409, "STALE_SEQ", detail)


class RuleCompilationError(NightWatchError):
    def __init__(self, detail: str = "Failed to compile ruleset") -> None:
        super().__init__(422, "COMPILATION_FAILED", detail)
