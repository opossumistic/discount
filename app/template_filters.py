from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def _parse_dt(value: Any) -> datetime | date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        head = text[:10]
        if len(head) >= 10 and head[4] == "-" and head[7] == "-":
            try:
                return date(int(head[0:4]), int(head[5:7]), int(head[8:10]))
            except ValueError:
                return None
        return None


def de_date(value: Any) -> str:
    """Format ISO-ish dates as dd.mm.yyyy (calendar date, no TZ shift)."""
    parsed = _parse_dt(value)
    if parsed is None:
        return "?" if value in (None, "") else str(value)
    if isinstance(parsed, datetime):
        local = parsed if parsed.tzinfo is None else parsed.astimezone(BERLIN)
        return local.strftime("%d.%m.%Y")
    return parsed.strftime("%d.%m.%Y")


def de_datetime(value: Any) -> str:
    """Format ISO timestamps as dd.mm.yy HH:MM in Europe/Berlin."""
    if value is None or value == "":
        return "?"
    parsed = _parse_dt(value)
    if isinstance(parsed, datetime):
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(BERLIN).strftime("%d.%m.%y %H:%M")
    if isinstance(parsed, date):
        return parsed.strftime("%d.%m.%y")
    return str(value)


def de_money(value: Any) -> str:
    """Format number as German money without currency symbol."""
    if value is None or value == "":
        return "—"
    try:
        return f"{float(value):.2f}".replace(".", ",")
    except (TypeError, ValueError):
        return str(value)


def match_kind(reason: Any) -> str:
    """exact art_id=… → exact; everything else → fuzzy/alternative."""
    text = str(reason or "").casefold()
    return "exact" if text.startswith("exact") else "fuzzy"


def match_kind_label(reason: Any) -> str:
    return "Treffer" if match_kind(reason) == "exact" else "Alternative"


def register_filters(env) -> None:
    env.filters["de_date"] = de_date
    env.filters["de_datetime"] = de_datetime
    env.filters["de_money"] = de_money
    env.filters["match_kind"] = match_kind
    env.filters["match_kind_label"] = match_kind_label
