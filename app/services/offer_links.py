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


def build_offer_url(*, source: str, title: str, raw: dict[str, Any]) -> str | None:
    """Best-effort public URL. Store offers have no stable PDP in the API."""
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
        # Universal link into Lidl Plus coupons list (no stable per-coupon deep link
        # for our UUID promotion IDs). Detail URLs like /coupons/detail/DISC… are
        # marketing IDs, not the promotions API ids we store.
        return "https://lidlplus.com/coupons"

    return None
