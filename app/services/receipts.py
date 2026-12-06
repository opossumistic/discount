from __future__ import annotations

import html
import re
from typing import Any

from bs4 import BeautifulSoup

from app.services.normalize import normalize_art_id, normalize_name


def parse_money(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def parse_unit_price(value: Any) -> float | None:
    """Parse Lidl unit prices like '1,99' / '1.99' into float euros."""
    if value is None:
        return None
    text = str(value).strip().replace("€", "").replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        amount = float(text)
    except ValueError:
        return None
    if amount < 0:
        return None
    return amount


def parse_receipt_items(receipt: dict[str, Any]) -> list[dict[str, Any]]:
    items_line = receipt.get("itemsLine")
    if isinstance(items_line, list):
        return [_from_items_line(item) for item in items_line if isinstance(item, dict)]

    html_receipt = receipt.get("htmlPrintedReceipt")
    if isinstance(html_receipt, str) and html_receipt.strip():
        return _from_html(html_receipt)

    return []


def _from_items_line(item: dict[str, Any]) -> dict[str, Any]:
    name = html.unescape(str(item.get("name") or "")).strip()
    art_id = normalize_art_id(item.get("codeInput"))
    quantity = item.get("quantity") or "1"
    return {
        "art_id": art_id or normalize_name(name) or name,
        "name": name,
        "normalized_name": normalize_name(name),
        "quantity": str(quantity),
        "unit_price": parse_money(item.get("currentUnitPrice")),
        "is_weight": bool(item.get("isWeight")),
    }


_ARTICLE_RE = re.compile(
    r'<span[^>]*class="[^"]*article[^"]*"[^>]*>',
    re.IGNORECASE,
)


def _from_html(raw_html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(raw_html, "lxml")
    items: list[dict[str, Any]] = []
    for span in soup.select("span.article"):
        name = html.unescape(span.get("data-art-description") or span.get_text(" ", strip=True))
        art_id = normalize_art_id(span.get("data-art-id"))
        quantity = span.get("data-art-quantity") or "1"
        items.append(
            {
                "art_id": art_id or normalize_name(name) or name,
                "name": name,
                "normalized_name": normalize_name(name),
                "quantity": str(quantity),
                "unit_price": parse_money(span.get("data-unit-price")),
                "is_weight": False,
            }
        )
    if items:
        return items

    # Fallback if class selectors miss due to markup quirks.
    for match in _ARTICLE_RE.finditer(raw_html):
        tag = match.group(0)
        art_id = normalize_art_id(_attr(tag, "data-art-id"))
        name = html.unescape(_attr(tag, "data-art-description") or "")
        if not name:
            continue
        items.append(
            {
                "art_id": art_id or normalize_name(name) or name,
                "name": name,
                "normalized_name": normalize_name(name),
                "quantity": _attr(tag, "data-art-quantity") or "1",
                "unit_price": parse_money(_attr(tag, "data-unit-price")),
                "is_weight": False,
            }
        )
    return items


def _attr(tag: str, name: str) -> str | None:
    match = re.search(rf'{name}="([^"]*)"', tag)
    return match.group(1) if match else None


def receipt_store(receipt: dict[str, Any]) -> tuple[str | None, str | None]:
    store = receipt.get("store") or {}
    if not isinstance(store, dict):
        return None, None
    store_id = store.get("id") or store.get("storeId") or store.get("storeKey")
    name = store.get("name")
    locality = store.get("locality")
    label = ", ".join(part for part in (name, locality) if part) or None
    return (str(store_id) if store_id else None), label