"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    """Runtime configuration for Night Watch service."""

    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = int(os.getenv("PORT", "8000"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    request_timeout_s: float = float(os.getenv("REQUEST_TIMEOUT_S", "7.8"))
    default_gap_timeout_ms: int = int(os.getenv("DEFAULT_GAP_TIMEOUT_MS", "1500"))


settings = Settings()
