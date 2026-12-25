"""Shared validation helpers for public SDK boundaries."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import math


def require_string(value: object, field: str, *, max_length: int, allow_blank: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not allow_blank and not value.strip():
        raise ValueError(f"{field} must not be empty or whitespace")
    if len(value) > max_length:
        raise ValueError(f"{field} must be at most {max_length} characters")
    return value


def optional_string(value: object, field: str, *, max_length: int) -> str | None:
    if value is None:
        return None
    return require_string(value, field, max_length=max_length)


def require_mapping(value: object, field: str, *, allow_none: bool = False) -> dict:
    if value is None and allow_none:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be a mapping/dict")
    return dict(value)


def normalize_utc(value: datetime | None, *, field: str = "now") -> datetime:
    """Return an aware UTC datetime; naive values are interpreted as UTC for compatibility."""
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def require_positive_seconds(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number of seconds or timedelta")
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{field} must be a finite value greater than zero")
    return seconds
