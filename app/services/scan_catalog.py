from __future__ import annotations

import json
from typing import Any


def build_scan_catalog(conn) -> dict[str, Any]:
    """Compact catalog for client-side barcode → offer lookup."""
    products = []
    for row in conn.execute(
        """
        SELECT art_id, name, normalized_name, last_bought, buy_count,
               last_price, min_price, watched
        FROM products
        WHERE ignored = 0
        ORDER BY buy_count DESC, name ASC
        """
    ):
        products.append(
            {
                "art_id": row["art_id"],
                "name": row["name"],
                "normalized_name": row["normalized_name"] or "",
                "last_bought": row["last_bought"],
                "buy_count": row["buy_count"],
                "last_price": row["last_price"],
                "min_price": row["min_price"],
                "watched": bool(row["watched"]),
            }
        )

    offers = []
    for row in conn.execute(
        """
        SELECT id, source, external_id, title, brand, image, url,
               offer_price, list_price, savings_amount, savings_pct,
               valid_from, valid_to, is_activated, product_ids_json
        FROM offers
        ORDER BY source, title
        """
    ):
        try:
            product_ids = json.loads(row["product_ids_json"] or "[]")
        except json.JSONDecodeError:
            product_ids = []
        if not isinstance(product_ids, list):
            product_ids = []
        offers.append(
            {
                "id": row["id"],
                "source": row["source"],
                "external_id": row["external_id"],
                "title": row["title"],
                "brand": row["brand"],
                "image": row["image"],
                "url": row["url"],
                "offer_price": row["offer_price"],
                "list_price": row["list_price"],
                "savings_amount": row["savings_amount"],
                "savings_pct": row["savings_pct"],
                "valid_from": row["valid_from"],
                "valid_to": row["valid_to"],
                "is_activated": bool(row["is_activated"]),
                "product_ids": [str(x) for x in product_ids if x],
            }
        )

    return {"products": products, "offers": offers}
