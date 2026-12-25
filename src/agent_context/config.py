"""Typed configuration for the Agent Context SDK."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, replace

from agent_context.persistence.database import Database


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean (true/false, 1/0, yes/no, on/off)")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc


@dataclass(frozen=True, slots=True)
class ContextConfig:
    """Immutable SDK configuration; explicit constructor values override env vars."""

    database_url: str = "sqlite+aiosqlite:///./agent_context.db"
    echo: bool = False
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout: float = 30.0
    pool_recycle: int = 1800
    pool_pre_ping: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.database_url, str) or not self.database_url.strip():
            raise ValueError("database_url must be a non-empty string")
        # Reuse the adapter's URL and pool validation at configuration time.
        Database.normalize_url(self.database_url)
        for name, value in (("pool_size", self.pool_size), ("max_overflow", self.max_overflow), ("pool_recycle", self.pool_recycle)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
        if isinstance(self.pool_timeout, bool) or not isinstance(self.pool_timeout, (int, float)):
            raise ValueError("pool_timeout must be a number")
        if not math.isfinite(self.pool_timeout) or self.pool_timeout <= 0:
            raise ValueError("pool_timeout must be a finite number greater than zero")
        if self.pool_size < 0:
            raise ValueError("pool_size must be >= 0")
        if self.max_overflow < -1:
            raise ValueError("max_overflow must be >= -1")
        if self.pool_recycle < -1:
            raise ValueError("pool_recycle must be >= -1")
        if not isinstance(self.echo, bool) or not isinstance(self.pool_pre_ping, bool):
            raise ValueError("echo and pool_pre_ping must be booleans")

    @classmethod
    def from_env(cls, **overrides) -> "ContextConfig":
        """Load AGENT_CONTEXT_* settings, then apply explicit keyword overrides."""
        values = {
            "database_url": os.getenv(
                "AGENT_CONTEXT_DATABASE_URL", "sqlite+aiosqlite:///./agent_context.db"
            ),
            "echo": _env_bool("AGENT_CONTEXT_ECHO", False),
            "pool_size": _env_int("AGENT_CONTEXT_POOL_SIZE", 5),
            "max_overflow": _env_int("AGENT_CONTEXT_MAX_OVERFLOW", 10),
            "pool_timeout": _env_float("AGENT_CONTEXT_POOL_TIMEOUT", 30.0),
            "pool_recycle": _env_int("AGENT_CONTEXT_POOL_RECYCLE", 1800),
            "pool_pre_ping": _env_bool("AGENT_CONTEXT_POOL_PRE_PING", True),
        }
        unknown = set(overrides) - set(values)
        if unknown:
            raise TypeError(f"Unknown ContextConfig option(s): {', '.join(sorted(unknown))}")
        values.update({key: value for key, value in overrides.items() if value is not None})
        return cls(**values)

    def with_overrides(self, **overrides) -> "ContextConfig":
        unknown = set(overrides) - set(self.__dataclass_fields__)
        if unknown:
            raise TypeError(f"Unknown ContextConfig option(s): {', '.join(sorted(unknown))}")
        return replace(self, **{k: v for k, v in overrides.items() if v is not None})
