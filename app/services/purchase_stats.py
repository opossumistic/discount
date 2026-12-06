from __future__ import annotations

from collections import defaultdict
from typing import Any


def _parse_total(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace("€", "").replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def build_purchase_stats(conn, *, top_n: int = 25) -> dict[str, Any]:
    """Aggregate receipt/product stats for the synced window (typically 6 months)."""
    receipts = conn.execute(
        """
        SELECT date, total, store_id, store_name
        FROM receipts
        ORDER BY date DESC
        """
    ).fetchall()

    amounts: list[float] = []
    monthly: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"spend": 0.0, "receipts": 0}
    )
    stores: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"spend": 0.0, "receipts": 0}
    )

    for row in receipts:
        amount = _parse_total(row["total"])
        month = str(row["date"] or "")[:7] or "unbekannt"
        store = (row["store_name"] or row["store_id"] or "unbekannt").strip()
        monthly[month]["receipts"] = int(monthly[month]["receipts"]) + 1
        stores[store]["receipts"] = int(stores[store]["receipts"]) + 1
        if amount is not None:
            amounts.append(amount)
            monthly[month]["spend"] = float(monthly[month]["spend"]) + amount
            stores[store]["spend"] = float(stores[store]["spend"]) + amount

    receipt_count = len(receipts)
    total_spend = round(sum(amounts), 2)
    avg_basket = round(total_spend / len(amounts), 2) if amounts else 0.0

    product_row = conn.execute(
        """
        SELECT
            COUNT(*) AS product_count,
            COALESCE(SUM(buy_count), 0) AS line_buys
        FROM products
        WHERE ignored = 0
        """
    ).fetchone()

    top_products = conn.execute(
        """
        SELECT art_id, name, buy_count, last_bought, last_price, min_price
        FROM products
        WHERE ignored = 0
        ORDER BY buy_count DESC, last_bought DESC, name ASC
        LIMIT ?
        """,
        (top_n,),
    ).fetchall()

    monthly_rows = [
        {
            "month": month,
            "spend": round(float(vals["spend"]), 2),
            "receipts": int(vals["receipts"]),
        }
        for month, vals in sorted(monthly.items(), reverse=True)
    ]
    max_month_spend = max((r["spend"] for r in monthly_rows), default=0.0)

    store_rows = [
        {
            "store": store,
            "spend": round(float(vals["spend"]), 2),
            "receipts": int(vals["receipts"]),
        }
        for store, vals in stores.items()
    ]
    store_rows.sort(key=lambda r: (-r["spend"], -r["receipts"], r["store"]))

    first_date = receipts[-1]["date"] if receipts else None
    last_date = receipts[0]["date"] if receipts else None

    return {
        "receipt_count": receipt_count,
        "total_spend": total_spend,
        "avg_basket": avg_basket,
        "product_count": int(product_row["product_count"] or 0),
        "line_buys": int(product_row["line_buys"] or 0),
        "parsed_receipt_totals": len(amounts),
        "first_date": first_date,
        "last_date": last_date,
        "monthly": monthly_rows,
        "max_month_spend": max_month_spend,
        "top_products": top_products,
        "stores": store_rows[:10],
    }
