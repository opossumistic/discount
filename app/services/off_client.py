from __future__ import annotations

from typing import Any

import httpx


OFF_UA = "LidlDiscountDashboard/1.0 (personal; barcode resolve)"


def lookup_ean(ean: str, *, timeout: float = 12.0) -> dict[str, Any]:
    """Resolve EAN via Open Food Facts. Returns {ok, ean, name, brand, quantity, raw_name}."""
    digits = "".join(ch for ch in str(ean or "") if ch.isdigit())
    if len(digits) < 8:
        return {"ok": False, "ean": digits, "error": "invalid ean"}

    url = f"https://world.openfoodfacts.org/api/v2/product/{digits}"
    params = {
        "fields": "code,product_name,product_name_de,brands,quantity,stores,countries"
    }
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": OFF_UA}) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "ean": digits, "error": str(exc)}

    if int(data.get("status") or 0) != 1:
        return {"ok": False, "ean": digits, "error": "not found"}

    product = data.get("product") or {}
    name = (
        product.get("product_name_de")
        or product.get("product_name")
        or ""
    ).strip()
    brand = (product.get("brands") or "").split(",")[0].strip()
    if not name and not brand:
        return {"ok": False, "ean": digits, "error": "empty product"}

    return {
        "ok": True,
        "ean": str(product.get("code") or digits),
        "name": name,
        "brand": brand,
        "quantity": product.get("quantity"),
        "query": " ".join(part for part in (brand, name) if part).strip(),
    }
