from __future__ import annotations

from typing import Any

SORT_ORDERS = {
    "frequency": "p.watched DESC, p.buy_count DESC, m.score DESC, o.title ASC",
    "savings_eur": "p.watched DESC, o.savings_amount IS NULL, o.savings_amount DESC, p.buy_count DESC, m.score DESC",
    "savings_pct": "p.watched DESC, o.savings_pct IS NULL, o.savings_pct DESC, p.buy_count DESC, m.score DESC",
    "score": "p.watched DESC, m.score DESC, p.buy_count DESC, o.title ASC",
}


def query_matches(
    conn,
    *,
    source: str | None,
    band: str | None,
    inactive_only: bool,
    sort: str,
) -> list[Any]:
    sql = """
        SELECT
            m.score, m.band, m.reason,
            p.art_id, p.name AS product_name, p.last_bought, p.buy_count, p.watched,
            p.last_price, p.min_price,
            o.id AS offer_id, o.source, o.external_id, o.title AS offer_title,
            o.description, o.brand, o.image, o.url, o.valid_from, o.valid_to,
            o.is_activated, o.section, o.campaign,
            o.offer_price, o.list_price, o.savings_amount, o.savings_pct
        FROM matches m
        JOIN products p ON p.art_id = m.product_art_id
        JOIN offers o ON o.id = m.offer_id
        WHERE 1=1
    """
    params: list[Any] = []
    if source:
        sql += " AND o.source = ?"
        params.append(source)
    if band:
        sql += " AND m.band = ?"
        params.append(band)
    if inactive_only:
        sql += " AND (o.source != 'coupon' OR o.is_activated = 0)"
    order = SORT_ORDERS.get(sort) or SORT_ORDERS["frequency"]
    sql += f" ORDER BY {order}"
    return conn.execute(sql, params).fetchall()


def query_coupons(conn) -> list[Any]:
    """All in-store coupons for the Lidl Plus deep-link list."""
    return conn.execute(
        """
        SELECT
            id, external_id, title, description, brand, image, url,
            valid_from, valid_to, is_activated, section,
            offer_price, list_price, savings_amount, savings_pct
        FROM offers
        WHERE source = 'coupon'
        ORDER BY is_activated ASC, title ASC
        """
    ).fetchall()
