from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class LeafletClient:
    """Public Lidl Plus store offers + digital leaflet campaigns (no OAuth)."""

    STORES_API = "https://stores.lidlplus.com/api"
    OFFERS_API = "https://offers.lidlplus.com/app/api"
    LEAFLET_API = "https://digital-leaflet.lidlplus.com/api/v1"

    def __init__(self, settings: Settings, *, store_id: str | None = None) -> None:
        self.settings = settings
        self.store_id = store_id or settings.store_id
        self._client = httpx.Client(timeout=settings.http_timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> LeafletClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "App-Version": self.settings.app_version,
            "Operating-System": "Android",
            "Accept-Language": self.settings.language_lower,
            "Country": self.settings.country_upper,
            "User-Agent": f"LidlPlus/{self.settings.app_version} Android okhttp/4.12.0",
            "Store-Id": self.store_id,
        }

    def resolve_store_id(self, query: str | None = None) -> dict[str, Any] | None:
        """Find a store in the national catalog (used for address confirmation)."""
        needle = (query or self.settings.store_address).casefold()
        response = self._client.get(
            f"{self.STORES_API}/v4/{self.settings.country_upper}",
            headers=self._headers(),
        )
        response.raise_for_status()
        stores = response.json()
        best = None
        for store in stores:
            blob = " ".join(
                str(store.get(k) or "")
                for k in ("storeKey", "name", "address", "postalCode", "locality")
            ).casefold()
            if "ivo-hauptmann" in blob or "ivo hauptmann" in blob:
                return store
            if needle and all(part in blob for part in ("22159", "ivo")):
                return store
            if self.settings.store_id and store.get("storeKey") == self.settings.store_id:
                best = store
        return best

    def list_store_offers(self, store_id: str | None = None) -> list[dict[str, Any]]:
        store = store_id or self.store_id
        url = f"{self.OFFERS_API}/v4/{self.settings.country_upper}/{store}/offers"
        response = self._client.get(url, headers=self._headers())
        response.raise_for_status()
        data = response.json()
        offers = data.get("offers") or []
        instore: list[dict[str, Any]] = []
        for offer in offers:
            channel = str(offer.get("redemptionChannel") or "").casefold()
            category = str(offer.get("category") or "").casefold()
            if channel == "online" or category == "online":
                continue
            if channel and channel not in {"store", ""}:
                # Keep unknown but drop explicit non-store channels.
                if "online" in channel:
                    continue
            offer = dict(offer)
            offer["_campaign"] = "Filialangebote"
            offer["_section"] = offer.get("category") or "Store"
            instore.append(offer)
        return instore

    def list_campaign_groups(self, store_id: str | None = None) -> list[dict[str, Any]]:
        store = store_id or self.store_id
        url = f"{self.LEAFLET_API}/{self.settings.country_upper}/campaignGroups"
        response = self._client.get(url, params={"storeId": store}, headers=self._headers())
        response.raise_for_status()
        data = response.json()
        return data.get("groups") or []

    def get_campaign(self, campaign_id: str, store_id: str | None = None) -> dict[str, Any]:
        store = store_id or self.store_id
        url = f"{self.LEAFLET_API}/{self.settings.country_upper}/campaigns/{campaign_id}"
        response = self._client.get(url, params={"storeId": store}, headers=self._headers())
        response.raise_for_status()
        return response.json()

    def list_leaflet_products(
        self,
        store_id: str | None = None,
        *,
        max_campaigns: int = 12,
    ) -> list[dict[str, Any]]:
        """Flatten digital-leaflet campaign products available in store.

        Caps campaign detail fetches to keep sync latency predictable.
        Prefers the first group (usually "Diese Woche").
        """
        products: list[dict[str, Any]] = []
        store = store_id or self.store_id
        groups = self.list_campaign_groups(store)
        fetched = 0
        for group in groups:
            group_title = group.get("title") or ""
            for campaign in group.get("campaigns") or []:
                if fetched >= max_campaigns:
                    return products
                campaign_id = str(campaign.get("id") or "")
                if not campaign_id:
                    continue
                try:
                    detail = self.get_campaign(campaign_id, store)
                    fetched += 1
                except httpx.HTTPError as exc:
                    logger.warning("Campaign %s failed: %s", campaign_id, exc)
                    continue
                campaign_title = detail.get("title") or campaign.get("title") or campaign_id
                for product in detail.get("products") or []:
                    if product.get("isStore") is False:
                        continue
                    if product.get("isOnline") and not product.get("isStore"):
                        continue
                    item = dict(product)
                    item["_campaign"] = campaign_title
                    item["_section"] = group_title
                    item["_campaign_id"] = campaign_id
                    products.append(item)
        return products