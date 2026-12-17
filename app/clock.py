from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.errors import ErrorCode, ToolError

IST = timezone(timedelta(hours=5, minutes=30))


class Clock:
    """Single source of truth for 'now', loaded from data/meta.json (never system clock)."""

    def __init__(self, meta_path: Path):
        with meta_path.open("r", encoding="utf-8") as f:
            meta = json.load(f)
        self._now = parse_iso_datetime(meta["now"])

    @property
    def now(self) -> datetime:
        return self._now


def parse_iso_datetime(value: str, require_timezone: bool = True) -> datetime:
    """Parse an ISO-8601 datetime string and normalize it to IST (+05:30)."""
    if not isinstance(value, str) or not value.strip():
        raise ToolError(ErrorCode.INVALID_REQUEST, "Datetime must be a non-empty ISO-8601 string.")

    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"

    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Invalid ISO-8601 datetime '{value}'. Expected format like '2026-12-28T17:30:00+05:30'.",
        ) from exc

    if dt.tzinfo is None:
        if require_timezone:
            raise ToolError(
                ErrorCode.NEEDS_CLARIFICATION,
                f"Datetime '{value}' is missing a timezone offset. Please specify IST (+05:30) or another explicit offset.",
            )
        dt = dt.replace(tzinfo=IST)

    return dt.astimezone(IST)


def format_ist(dt: datetime) -> str:
    """Format a timezone-aware datetime as canonical IST ISO-8601 string."""
    return dt.astimezone(IST).isoformat()


def parse_flexible_date(value: str) -> date:
    """Parse either ISO YYYY-MM-DD or Indian DD/MM/YYYY dates found in operational data."""
    if not isinstance(value, str) or not value.strip():
        raise ToolError(ErrorCode.INVALID_REQUEST, "Date must be a non-empty YYYY-MM-DD string.")

    raw = value.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue

    raise ToolError(
        ErrorCode.INVALID_REQUEST,
        f"Invalid date '{value}'. Expected YYYY-MM-DD.",
    )


def parse_strict_iso_date(value: str, field_name: str) -> date:
    """Strict YYYY-MM-DD parser for API query arguments like 'from' and 'to'."""
    if not isinstance(value, str) or not value.strip():
        raise ToolError(ErrorCode.INVALID_REQUEST, f"'{field_name}' must be a YYYY-MM-DD date string.")
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Invalid '{field_name}' date '{value}'. Expected YYYY-MM-DD.",
        ) from exc