from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import Settings
from app.db import dumps, get_meta, set_meta, utc_now_iso
from app.services.leaflet_client import LeafletClient
from app.services.lidl_client import LidlAuthError, LidlClient
from app.services.matching import match_product_to_offers, prepare_offer_for_match
from app.services.normalize import normalize_art_id, normalize_name
from app.services.art_id_store import ArtIdStore
from app.services.offer_links import build_offer_url
from app.services.receipts import parse_receipt_items, parse_unit_price, receipt_store
from app.services.savings import extract_price_info
from app.services.token_store import TokenStore

logger = logging.getLogger(__name__)


class SyncService:
    def __init__(
        self,
        settings: Settings,
        token_store: TokenStore,
        ignore_store: ArtIdStore | None = None,
        watch_store: ArtIdStore | None = None,
    ) -> None:
        self.settings = settings
        self.token_store = token_store
        self.ignore_store = ignore_store or ArtIdStore(settings.ignore_file)
        self.watch_store = watch_store or ArtIdStore(settings.watch_file)
        self._lock = threading.Lock()

    def sync_all(self, conn, *, store_id_override: str | None = None) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "error": "Sync läuft bereits"}
        try:
            store_id = store_id_override or self.settings.store_id
            set_meta(conn, "store_id", store_id)
            set_meta(conn, "store_address", self.settings.store_address)

            stats: dict[str, Any] = {
                "ok": True,
                "store_id": store_id,
                "receipts": 0,
                "products": 0,
                "coupon_offers": 0,
                "leaflet_offers": 0,
                "matches": 0,
                "warnings": [],
            }

            # Offers first (public) so dashboard works even without auth.
            leaflet_offers = self._sync_leaflet_offers(conn, store_id)
            stats["leaflet_offers"] = leaflet_offers

            try:
                with LidlClient(
                    self.settings, self.token_store, store_id=store_id
                ) as lidl:
                    stats["receipts"], stats["products"] = self._sync_receipts(conn, lidl)
                    stats["coupon_offers"] = self._sync_coupons(conn, lidl, store_id)
            except LidlAuthError as exc:
                stats["warnings"].append(str(exc))
            except Exception as exc:  # noqa: BLE001 - surface in UI
                logger.exception("Authenticated sync failed")
                stats["warnings"].append(f"Lidl-Account Sync fehlgeschlagen: {exc}")

            stats["ignored"] = self._apply_ignores(conn)
            stats["watched"] = self._apply_watches(conn)
            stats["priced"] = self.refresh_prices_from_stored_receipts(conn)
            stats["matches"] = self._recompute_matches(conn)
            set_meta(conn, "last_sync", utc_now_iso())
            set_meta(conn, "last_sync_stats", dumps(stats))
            return stats
        finally:
            self._lock.release()

    def ignore_product(self, conn, art_id: str) -> None:
        art_id = art_id.strip()
        if not art_id:
            return
        self.ignore_store.add(art_id)
        conn.execute("UPDATE products SET ignored = 1 WHERE art_id = ?", (art_id,))
        conn.execute("DELETE FROM matches WHERE product_art_id = ?", (art_id,))

    def unignore_product(self, conn, art_id: str) -> None:
        art_id = art_id.strip()
        if not art_id:
            return
        self.ignore_store.remove(art_id)
        conn.execute("UPDATE products SET ignored = 0 WHERE art_id = ?", (art_id,))
        self._recompute_matches(conn)

    def watch_product(self, conn, art_id: str) -> None:
        art_id = art_id.strip()
        if not art_id:
            return
        self.watch_store.add(art_id)
        conn.execute("UPDATE products SET watched = 1 WHERE art_id = ?", (art_id,))

    def unwatch_product(self, conn, art_id: str) -> None:
        art_id = art_id.strip()
        if not art_id:
            return
        self.watch_store.remove(art_id)
        conn.execute("UPDATE products SET watched = 0 WHERE art_id = ?", (art_id,))

    def _apply_ignores(self, conn) -> int:
        ignored_ids = self.ignore_store.read()
        conn.execute("UPDATE products SET ignored = 0")
        for art_id in ignored_ids:
            conn.execute("UPDATE products SET ignored = 1 WHERE art_id = ?", (art_id,))
            conn.execute("DELETE FROM matches WHERE product_art_id = ?", (art_id,))
        return len(ignored_ids)

    def _apply_watches(self, conn) -> int:
        watched_ids = self.watch_store.read()
        conn.execute("UPDATE products SET watched = 0")
        for art_id in watched_ids:
            conn.execute("UPDATE products SET watched = 1 WHERE art_id = ?", (art_id,))
        return len(watched_ids)

    def refresh_prices_from_stored_receipts(self, conn) -> int:
        """Recompute buy_count + last/min unit prices from stored receipt JSON."""
        import json

        rows = conn.execute(
            "SELECT date, raw_json FROM receipts ORDER BY date ASC"
        ).fetchall()
        agg: dict[str, dict[str, Any]] = {}
        for row in rows:
            date = str(row["date"] or "")
            try:
                payload = json.loads(row["raw_json"])
            except json.JSONDecodeError:
                continue
            for item in parse_receipt_items(payload):
                art_id = str(item.get("art_id") or "")
                if not art_id:
                    continue
                entry = agg.setdefault(
                    art_id,
                    {
                        "buy_count": 0,
                        "last_price": None,
                        "min_price": None,
                        "last_bought": "",
                    },
                )
                entry["buy_count"] += 1
                amount = parse_unit_price(item.get("unit_price"))
                if amount is None:
                    continue
                if entry["min_price"] is None or amount < float(entry["min_price"]):
                    entry["min_price"] = amount
                if date >= str(entry["last_bought"]):
                    entry["last_bought"] = date
                    entry["last_price"] = amount

        updated = 0
        for art_id, entry in agg.items():
            cur = conn.execute(
                """
                UPDATE products
                SET buy_count = ?, last_price = ?, min_price = ?
                WHERE art_id = ?
                """,
                (
                    entry["buy_count"],
                    entry["last_price"],
                    entry["min_price"],
                    art_id,
                ),
            )
            updated += cur.rowcount
        return updated

    def _cutoff(self) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=30 * self.settings.receipt_months)

    def _sync_receipts(self, conn, lidl: LidlClient) -> tuple[int, int]:
        cutoff = self._cutoff()
        summaries = lidl.list_tickets()
        kept = 0
        product_agg: dict[str, dict[str, Any]] = {}

        for summary in summaries:
            ticket_id = str(summary.get("id") or "")
            if not ticket_id:
                continue
            date_raw = summary.get("date") or ""
            try:
                date = datetime.fromisoformat(str(date_raw).replace("Z", "+00:00"))
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
            except ValueError:
                date = datetime.now(timezone.utc)

            if date < cutoff:
                # Tickets are newest-first; stop early.
                break

            detail = lidl.get_ticket(ticket_id)
            store_id, store_name = receipt_store(detail)
            conn.execute(
                """
                INSERT INTO receipts(id, date, store_id, store_name, total, raw_json)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    date=excluded.date,
                    store_id=excluded.store_id,
                    store_name=excluded.store_name,
                    total=excluded.total,
                    raw_json=excluded.raw_json
                """,
                (
                    ticket_id,
                    date.isoformat(),
                    store_id,
                    store_name,
                    str(detail.get("totalAmount") or summary.get("totalAmount") or ""),
                    dumps(detail),
                ),
            )
            kept += 1

            for item in parse_receipt_items(detail):
                art_id = str(item["art_id"])
                if not art_id:
                    continue
                price = parse_unit_price(item.get("unit_price"))
                agg = product_agg.setdefault(
                    art_id,
                    {
                        "name": item["name"],
                        "normalized_name": item["normalized_name"],
                        "last_bought": date.isoformat(),
                        "buy_count": 0,
                        "last_price": price,
                        "min_price": price,
                    },
                )
                agg["buy_count"] += 1
                if price is not None:
                    if agg["min_price"] is None or price < float(agg["min_price"]):
                        agg["min_price"] = price
                if date.isoformat() >= str(agg["last_bought"]):
                    agg["last_bought"] = date.isoformat()
                    agg["name"] = item["name"]
                    agg["normalized_name"] = item["normalized_name"]
                    if price is not None:
                        agg["last_price"] = price

        # Drop stale receipts outside window
        conn.execute("DELETE FROM receipts WHERE date < ?", (cutoff.isoformat(),))

        for art_id, agg in product_agg.items():
            existing = conn.execute(
                "SELECT ignored, watched FROM products WHERE art_id = ?",
                (art_id,),
            ).fetchone()
            ignored = int(existing["ignored"]) if existing else 0
            watched = int(existing["watched"]) if existing else 0
            conn.execute(
                """
                INSERT INTO products(
                    art_id, name, normalized_name, last_bought, buy_count,
                    ignored, watched, last_price, min_price
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(art_id) DO UPDATE SET
                    name=excluded.name,
                    normalized_name=excluded.normalized_name,
                    last_bought=excluded.last_bought,
                    buy_count=excluded.buy_count,
                    last_price=excluded.last_price,
                    min_price=excluded.min_price
                """,
                (
                    art_id,
                    agg["name"],
                    agg["normalized_name"],
                    agg["last_bought"],
                    agg["buy_count"],
                    ignored,
                    watched,
                    agg.get("last_price"),
                    agg.get("min_price"),
                ),
            )

        # Drop products outside the receipt window unless ignored or watched.
        if product_agg:
            placeholders = ",".join("?" for _ in product_agg)
            conn.execute(
                f"""
                DELETE FROM products
                WHERE art_id NOT IN ({placeholders})
                  AND ignored = 0
                  AND watched = 0
                """,
                tuple(product_agg.keys()),
            )

        return kept, len(product_agg)

    def _sync_coupons(self, conn, lidl: LidlClient, store_id: str) -> int:
        conn.execute(
            """
            DELETE FROM matches
            WHERE offer_id IN (SELECT id FROM offers WHERE source = 'coupon')
            """
        )
        conn.execute("DELETE FROM offers WHERE source = 'coupon'")
        coupons = lidl.list_instore_coupons()
        count = 0
        for coupon in coupons:
            external_id = str(coupon.get("id") or coupon.get("promotionId") or "")
            if not external_id:
                continue
            title = (
                coupon.get("title")
                or coupon.get("offerTitle")
                or coupon.get("promotionId")
                or external_id
            )
            description_parts = [
                coupon.get("offerDescriptionShort"),
                coupon.get("offerTitle"),
            ]
            discount = coupon.get("discount")
            if isinstance(discount, dict):
                description_parts.extend([discount.get("title"), discount.get("description")])
            description = " · ".join(str(p) for p in description_parts if p)
            validity = coupon.get("validity") or {}
            valid_from = (
                coupon.get("startValidityDate")
                or (validity.get("start") if isinstance(validity, dict) else None)
            )
            valid_to = (
                coupon.get("endValidityDate")
                or (validity.get("end") if isinstance(validity, dict) else None)
            )
            url = build_offer_url(source="coupon", title=str(title), raw=coupon)
            prices = extract_price_info(coupon)
            conn.execute(
                """
                INSERT INTO offers(
                    source, external_id, title, description, brand, image, url,
                    offer_price, list_price, savings_amount, savings_pct,
                    valid_from, valid_to, is_activated, section, campaign,
                    store_scope, product_ids_json, raw_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "coupon",
                    external_id,
                    str(title),
                    description,
                    coupon.get("brand"),
                    coupon.get("image"),
                    url,
                    prices["offer_price"],
                    prices["list_price"],
                    prices["savings_amount"],
                    prices["savings_pct"],
                    str(valid_from) if valid_from else None,
                    str(valid_to) if valid_to else None,
                    1 if coupon.get("isActivated") else 0,
                    coupon.get("_section"),
                    None,
                    store_id,
                    dumps([]),
                    dumps(coupon),
                ),
            )
            count += 1
        return count

    def _sync_leaflet_offers(self, conn, store_id: str) -> int:
        conn.execute(
            """
            DELETE FROM matches
            WHERE offer_id IN (SELECT id FROM offers WHERE source = 'leaflet')
            """
        )
        conn.execute("DELETE FROM offers WHERE source = 'leaflet'")
        count = 0
        with LeafletClient(self.settings, store_id=store_id) as leaflet:
            # App store offers (best matching via productIds)
            try:
                for offer in leaflet.list_store_offers(store_id):
                    count += self._insert_leaflet_store_offer(conn, offer, store_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Store offers sync failed")
                set_meta(conn, "leaflet_store_error", str(exc))

            # Digital leaflet campaign products (store-only)
            try:
                for product in leaflet.list_leaflet_products(store_id):
                    count += self._insert_leaflet_campaign_product(conn, product, store_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Digital leaflet sync failed")
                set_meta(conn, "leaflet_campaign_error", str(exc))
        return count

    def _insert_leaflet_store_offer(self, conn, offer: dict[str, Any], store_id: str) -> int:
        external_id = str(offer.get("id") or "")
        if not external_id:
            return 0
        title = " ".join(
            part for part in (offer.get("brand"), offer.get("title")) if part
        ).strip() or external_id
        description = " · ".join(
            str(p)
            for p in (
                (offer.get("priceBox") or {}).get("discountMessage"),
                offer.get("packaging"),
                offer.get("pricePerUnit"),
            )
            if p
        )
        product_ids = [normalize_art_id(x) for x in (offer.get("productIds") or [])]
        product_ids = [x for x in product_ids if x]
        url = build_offer_url(source="leaflet", title=title, raw=offer)
        prices = extract_price_info(offer)
        conn.execute(
            """
            INSERT INTO offers(
                source, external_id, title, description, brand, image, url,
                offer_price, list_price, savings_amount, savings_pct,
                valid_from, valid_to, is_activated, section, campaign,
                store_scope, product_ids_json, raw_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
            ON CONFLICT(source, external_id) DO UPDATE SET
                title=excluded.title,
                description=excluded.description,
                brand=excluded.brand,
                image=excluded.image,
                url=excluded.url,
                offer_price=excluded.offer_price,
                list_price=excluded.list_price,
                savings_amount=excluded.savings_amount,
                savings_pct=excluded.savings_pct,
                valid_from=excluded.valid_from,
                valid_to=excluded.valid_to,
                section=excluded.section,
                campaign=excluded.campaign,
                product_ids_json=excluded.product_ids_json,
                raw_json=excluded.raw_json
            """,
            (
                "leaflet",
                external_id,
                title,
                description,
                offer.get("brand"),
                offer.get("imageUrl"),
                url,
                prices["offer_price"],
                prices["list_price"],
                prices["savings_amount"],
                prices["savings_pct"],
                offer.get("startValidityDate"),
                offer.get("endValidityDate"),
                offer.get("_section") or offer.get("category"),
                offer.get("_campaign") or "Filialangebote",
                store_id,
                dumps(product_ids),
                dumps(offer),
            ),
        )
        return 1

    def _insert_leaflet_campaign_product(self, conn, product: dict[str, Any], store_id: str) -> int:
        external_id = str(product.get("id") or product.get("articleNumber") or "")
        if not external_id:
            return 0
        # Avoid colliding with store-offer UUIDs by namespacing campaign products.
        external_id = f"campaign:{external_id}"
        title = " ".join(
            part for part in (product.get("brand"), product.get("title")) if part
        ).strip() or external_id
        price = product.get("mainPrice") or {}
        description = " · ".join(
            str(p)
            for p in (
                product.get("subtitle"),
                price.get("discount"),
                f"{price.get('price')} {price.get('symbol')}" if price.get("price") else None,
            )
            if p
        )
        product_ids = [
            normalize_art_id(product.get("articleNumber")),
            normalize_art_id(product.get("wawiId")),
        ]
        product_ids = [x for x in product_ids if x]
        url = build_offer_url(source="leaflet", title=title, raw=product)
        prices = extract_price_info(product)
        conn.execute(
            """
            INSERT INTO offers(
                source, external_id, title, description, brand, image, url,
                offer_price, list_price, savings_amount, savings_pct,
                valid_from, valid_to, is_activated, section, campaign,
                store_scope, product_ids_json, raw_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0, ?, ?, ?, ?, ?)
            ON CONFLICT(source, external_id) DO UPDATE SET
                title=excluded.title,
                description=excluded.description,
                brand=excluded.brand,
                image=excluded.image,
                url=excluded.url,
                offer_price=excluded.offer_price,
                list_price=excluded.list_price,
                savings_amount=excluded.savings_amount,
                savings_pct=excluded.savings_pct,
                section=excluded.section,
                campaign=excluded.campaign,
                product_ids_json=excluded.product_ids_json,
                raw_json=excluded.raw_json
            """,
            (
                "leaflet",
                external_id,
                title,
                description,
                product.get("brand"),
                product.get("imageUrl"),
                url,
                prices["offer_price"],
                prices["list_price"],
                prices["savings_amount"],
                prices["savings_pct"],
                product.get("_section"),
                product.get("_campaign"),
                store_id,
                dumps(product_ids),
                dumps(product),
            ),
        )
        return 1

    def _recompute_matches(self, conn) -> int:
        conn.execute("DELETE FROM matches")
        products = conn.execute(
            "SELECT art_id, name, normalized_name FROM products WHERE ignored = 0"
        ).fetchall()
        offers = conn.execute(
            """
            SELECT id, source, external_id, title, description, brand, product_ids_json, raw_json
            FROM offers
            """
        ).fetchall()

        prepared_offers: list[dict[str, Any]] = []
        id_by_key: dict[str, int] = {}
        for offer in offers:
            import json

            raw = json.loads(offer["raw_json"])
            product_ids = json.loads(offer["product_ids_json"] or "[]")
            prepared = prepare_offer_for_match(
                {
                    **raw,
                    "title": offer["title"],
                    "description": offer["description"],
                    "brand": offer["brand"],
                    "productIds": product_ids,
                    "_key": f"{offer['source']}:{offer['external_id']}",
                    "external_id": offer["external_id"],
                    "id": offer["external_id"],
                }
            )
            prepared_offers.append(prepared)
            id_by_key[prepared["_key"]] = int(offer["id"])

        count = 0
        for product in products:
            matches = match_product_to_offers(
                {
                    "art_id": product["art_id"],
                    "name": product["name"],
                    "normalized_name": product["normalized_name"]
                    or normalize_name(product["name"]),
                },
                prepared_offers,
                min_score=self.settings.match_min_score,
                top_n=self.settings.match_top_n,
            )
            for match in matches:
                offer_id = id_by_key.get(match.offer_key)
                if not offer_id:
                    continue
                conn.execute(
                    """
                    INSERT INTO matches(product_art_id, offer_id, score, band, reason)
                    VALUES(?, ?, ?, ?, ?)
                    """,
                    (
                        match.product_art_id,
                        offer_id,
                        match.score,
                        match.band,
                        match.reason,
                    ),
                )
                count += 1
        return count

    def activate_coupon(self, conn, offer_db_id: int) -> dict[str, Any]:
        row = conn.execute(
            "SELECT * FROM offers WHERE id = ? AND source = 'coupon'",
            (offer_db_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Coupon nicht gefunden"}
        with LidlClient(self.settings, self.token_store) as lidl:
            lidl.activate_coupon(row["external_id"])
        conn.execute("UPDATE offers SET is_activated = 1 WHERE id = ?", (offer_db_id,))
        return {"ok": True, "external_id": row["external_id"]}