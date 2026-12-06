from __future__ import annotations

import re
from typing import Any


_PCT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")


def extract_savings(raw: dict[str, Any]) -> tuple[float | None, float | None]:
    """Return (absolute € savings, percent). Missing values stay None."""
    amount: float | None = None
    pct: float | None = None

    price_box = raw.get("priceBox") or {}
    amount, pct = _from_pair(
        price_box.get("largePartNumeric"),
        price_box.get("smallPartNumeric"),
    )
    if pct is None:
        pct = _from_message(price_box.get("discountMessage"))

    main = raw.get("mainPrice") or {}
    if amount is None or pct is None:
        a2, p2 = _from_pair(main.get("price"), main.get("oldPrice"))
        amount = amount if amount is not None else a2
        pct = pct if pct is not None else p2
    if pct is None:
        pct = _from_message(main.get("discount"))

    discount = raw.get("discount")
    if isinstance(discount, dict) and pct is None:
        pct = _from_message(
            " ".join(
                str(x)
                for x in (discount.get("title"), discount.get("description"))
                if x
            )
        )

    return amount, pct


def _from_pair(new: Any, old: Any) -> tuple[float | None, float | None]:
    try:
        new_f = float(new) if new is not None else None
        old_f = float(old) if old is not None else None
    except (TypeError, ValueError):
        return None, None
    if new_f is None or old_f is None or old_f <= 0 or new_f < 0 or new_f >= old_f:
        return None, None
    amount = round(old_f - new_f, 2)
    pct = round(100.0 * (old_f - new_f) / old_f, 1)
    return amount, pct


def _from_message(value: Any) -> float | None:
    if not value:
        return None
    match = _PCT_RE.search(str(value).replace(",", "."))
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None
