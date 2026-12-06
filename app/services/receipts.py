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
    if isinstance(items_line, list) and items_line:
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

# Weight / detail rows (same art_id, next purchase_list_line_*) have no product name text.
_WEIGHT_MARKERS = frozenset({"kg x", "EUR/kg", "€/kg"})


def _from_html(raw_html: str) -> list[dict[str, Any]]:
    """Parse printed receipt HTML.

    Lidl repeats many <span class="article"> nodes per logical line (name, blanks,
    tax, totals). We collapse by purchase_list_line_* id and keep only the main
    product row (description appears as visible text), using data-unit-price as
    Stückpreis — never the line total (e.g. qty 2 × 0,79 → unit 0,79, total 1,58).
    """
    soup = BeautifulSoup(raw_html, "lxml")
    by_line: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    for span in soup.select("span.article"):
        art_raw = span.get("data-art-id")
        desc = html.unescape(span.get("data-art-description") or "").strip()
        if not art_raw and not desc:
            continue
        line_id = span.get("id") or f"anon:{art_raw}:{desc}:{len(by_line)}"
        text = span.get_text(" ", strip=True)
        entry = by_line.get(line_id)
        if entry is None:
            entry = {
                "art_id": normalize_art_id(art_raw),
                "name": desc,
                "quantity": span.get("data-art-quantity") or "1",
                "unit_price": parse_money(span.get("data-unit-price")),
                "texts": [],
            }
            by_line[line_id] = entry
            order.append(line_id)
        if text:
            entry["texts"].append(text)
        # Prefer attrs from the named span when present.
        if desc and text == desc:
            entry["name"] = desc
            entry["art_id"] = normalize_art_id(art_raw) or entry["art_id"]
            entry["quantity"] = span.get("data-art-quantity") or entry["quantity"]
            entry["unit_price"] = parse_money(span.get("data-unit-price")) or entry[
                "unit_price"
            ]

    items: list[dict[str, Any]] = []
    for line_id in order:
        entry = by_line[line_id]
        name = entry["name"]
        texts = entry["texts"]
        if not name:
            continue
        if name not in texts:
            # Detail/weight continuation line (kg x / EUR/kg), not a purchase.
            continue
        if _WEIGHT_MARKERS.intersection(texts):
            continue
        art_id = entry["art_id"] or normalize_name(name) or name
        items.append(
            {
                "art_id": art_id,
                "name": name,
                "normalized_name": normalize_name(name),
                "quantity": str(entry["quantity"] or "1"),
                "unit_price": entry["unit_price"],
                "is_weight": bool(entry.get("quantity") and "," in str(entry["quantity"])),
            }
        )

    if items:
        return items

    # Last-resort regex path: still collapse duplicate opening tags by id.
    return _from_html_regex_fallback(raw_html)


def _from_html_regex_fallback(raw_html: str) -> list[dict[str, Any]]:
    seen_ids: set[str] = set()
    items: list[dict[str, Any]] = []
    for match in _ARTICLE_RE.finditer(raw_html):
        tag = match.group(0)
        line_id = _attr(tag, "id") or ""
        if line_id and line_id in seen_ids:
            continue
        if line_id:
            seen_ids.add(line_id)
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
