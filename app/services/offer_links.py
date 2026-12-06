from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus


def _search_query(title: str, brand: str | None) -> str:
    title = (title or "").strip()
    brand = (brand or "").strip()
    if not brand:
        return title
    # Title often already contains the brand ("ALESTO Alesto Cashewkerne")
    if brand.casefold() in title.casefold():
        return title
    return f"{brand} {title}".strip()


def coupon_app_url(raw: dict[str, Any] | None = None, *, promotion_id: str | None = None) -> str:
    """Universal link that should open Lidl Plus on the coupon detail (best-effort).

    Marketing links use DISC… ids; the promotions API only exposes UUIDs.
    `/coupons/detail/{promotionId}` is covered by the app's AASA (`*` paths).
    Falls back to the coupons list if no id is available.
    """
    pid = (promotion_id or "").strip()
    if not pid and isinstance(raw, dict):
        pid = str(raw.get("promotionId") or raw.get("id") or "").strip()
    if pid:
        return f"https://lidlplus.com/coupons/detail/{pid}"
    return "https://lidlplus.com/coupons"


def build_offer_url(*, source: str, title: str, raw: dict[str, Any]) -> str | None:
    """Best-effort public / app URL. Store offers have no stable PDP in the API."""
    if source == "leaflet":
        campaign_id = raw.get("_campaign_id")
        if campaign_id:
            # Resolves via redirect, e.g. /c/a10107989 → campaign page
            return f"https://www.lidl.de/c/a{campaign_id}"
        # Filialangebote from offers.lidlplus.com → site search
        query = _search_query(title, raw.get("brand"))
        if query:
            return f"https://www.lidl.de/q/search?q={quote_plus(query)}"
        return None

    if source == "coupon":
        return coupon_app_url(raw)

    return None
