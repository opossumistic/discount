from __future__ import annotations

import re
from typing import Any


_PCT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")


def extract_price_info(raw: dict[str, Any]) -> dict[str, float | None]:
    """Offer/list prices + derived savings from Lidl offer payloads."""
    offer_price: float | None = None
    list_price: float | None = None
    amount: float | None = None
    pct: float | None = None

    price_box = raw.get("priceBox") or {}
    offer_price = _as_float(price_box.get("largePartNumeric"))
    list_price = _as_float(price_box.get("smallPartNumeric"))
    amount, pct = _from_pair(offer_price, list_price)
    if pct is None:
        pct = _from_message(price_box.get("discountMessage"))
    if pct is None and isinstance(price_box.get("largePartString"), str):
        pct = _from_message(price_box.get("largePartString"))

    main = raw.get("mainPrice") or {}
    if offer_price is None:
        offer_price = _as_float(main.get("price"))
    if list_price is None:
        list_price = _as_float(main.get("oldPrice"))
    if amount is None or pct is None:
        a2, p2 = _from_pair(offer_price, list_price)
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

    return {
        "offer_price": offer_price,
        "list_price": list_price,
        "savings_amount": amount,
        "savings_pct": pct,
    }


def extract_savings(raw: dict[str, Any]) -> tuple[float | None, float | None]:
    """Return (absolute € savings, percent). Missing values stay None."""
    info = extract_price_info(raw)
    return info["savings_amount"], info["savings_pct"]


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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
