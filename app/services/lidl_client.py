from __future__ import annotations

import base64
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.config import Settings
from app.services.token_store import TokenStore

logger = logging.getLogger(__name__)

ONLINE_SECTIONS = {"onlineshop", "online"}
ONLINE_CHANNELS = {"onlineshop", "online", "ecommerce"}
KEEP_SECTIONS = {"favoritestore", "allstores", "otherstores"}


class LidlAuthError(RuntimeError):
    pass


class LidlClient:
    """Thin authenticated client for tickets + in-store coupons."""

    AUTH_API = "https://accounts.lidl.com"
    TICKET_API = "https://tickets.lidlplus.com/api/v2"
    TICKET_V3_API = "https://tickets.lidlplus.com/api/v3"
    COUPONS_API = "https://coupons.lidlplus.com/app/api"
    CLIENT_ID = "LidlPlusNativeClient"

    def __init__(
        self,
        settings: Settings,
        token_store: TokenStore,
        *,
        store_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.token_store = token_store
        self.store_id = store_id or settings.store_id
        self._access_token = ""
        self._expires_at: datetime | None = None
        self._client = httpx.Client(timeout=settings.http_timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> LidlClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @property
    def has_refresh_token(self) -> bool:
        return bool(self.token_store.read() or self.settings.refresh_token)

    def _basic_auth(self) -> str:
        raw = f"{self.CLIENT_ID}:secret".encode()
        return base64.b64encode(raw).decode()

    def _ensure_access_token(self) -> str:
        now = datetime.now(timezone.utc)
        if self._access_token and self._expires_at and now + timedelta(seconds=30) < self._expires_at:
            return self._access_token
        refresh = self.token_store.read() or self.settings.refresh_token
        if not refresh:
            raise LidlAuthError(
                "Kein Refresh-Token. Einmalig via `python -m scripts.auth` einloggen "
                "oder LIDL_REFRESH_TOKEN / Token-Datei setzen."
            )
        response = self._client.post(
            f"{self.AUTH_API}/connect/token",
            headers={
                "Authorization": f"Basic {self._basic_auth()}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "refresh_token", "refresh_token": refresh},
        )
        if response.status_code >= 400:
            raise LidlAuthError(f"Token refresh failed ({response.status_code}): {response.text[:300]}")
        payload = response.json()
        self._access_token = payload["access_token"]
        self._expires_at = now + timedelta(seconds=int(payload.get("expires_in", 3600)))
        new_refresh = payload.get("refresh_token")
        if new_refresh:
            self.token_store.write(new_refresh)
        return self._access_token

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        token = self._ensure_access_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "App-Version": self.settings.app_version,
            "Operating-System": "Android",
            "App": "com.lidl.eci.lidlplus",
            "Accept-Language": self.settings.language_lower,
            "User-Agent": "okhttp/5.3.2",
            "OS-Version": "16",
            "Model": "sdk_gphone64_x86_64",
            "Brand": "Google",
            "deviceid": self.settings.device_id,
            "Country": self.settings.country_upper,
            "Store-Id": self.store_id,
        }
        if extra:
            headers.update(extra)
        return headers

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        headers = self._headers(kwargs.pop("headers", None))
        response = self._client.request(method, url, headers=headers, **kwargs)
        if response.status_code == 401:
            self._access_token = ""
            self._expires_at = None
            headers = self._headers(kwargs.get("headers"))
            response = self._client.request(method, url, headers=headers, **kwargs)
        response.raise_for_status()
        return response

    def list_tickets(self) -> list[dict[str, Any]]:
        country = self.settings.country_upper
        url = f"{self.TICKET_API}/{country}/tickets"
        tickets: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self._request(
                "GET",
                url,
                params={"pageNumber": page, "onlyFavorite": "false"},
            ).json()
            batch = data.get("tickets") or []
            tickets.extend(batch)
            total = int(data.get("totalCount") or len(tickets))
            if not batch or len(tickets) >= total:
                break
            page += 1
        return tickets

    def get_ticket(self, ticket_id: str) -> dict[str, Any]:
        country = self.settings.country_upper
        url = f"{self.TICKET_API}/{country}/tickets/{ticket_id}"
        try:
            return self._request("GET", url).json()
        except httpx.HTTPStatusError:
            fallback = f"{self.TICKET_V3_API}/{country}/tickets/{ticket_id}"
            return self._request("GET", fallback).json()

    def list_instore_coupons(self) -> list[dict[str, Any]]:
        url = f"{self.COUPONS_API}/v2/promotionslist"
        data = self._request("GET", url).json()
        coupons: list[dict[str, Any]] = []
        for section in data.get("sections") or []:
            section_name = str(section.get("name") or "")
            section_key = section_name.casefold().replace(" ", "")
            if section_key in ONLINE_SECTIONS or "online" in section_key:
                continue
            if KEEP_SECTIONS and section_key not in KEEP_SECTIONS and section_key:
                # Unknown section: keep unless channel says online-only.
                pass
            promotions = section.get("promotions") or section.get("coupons") or []
            for promo in promotions:
                if not isinstance(promo, dict):
                    continue
                if self._is_online_only(promo):
                    continue
                promo = dict(promo)
                promo["_section"] = section_name
                coupons.append(promo)
        return coupons

    @staticmethod
    def _is_online_only(promo: dict[str, Any]) -> bool:
        channel = str(promo.get("channel") or "").casefold()
        if channel in ONLINE_CHANNELS:
            return True
        channels = promo.get("channels") or []
        if isinstance(channels, list) and channels:
            normalized = {str(c).casefold() for c in channels}
            if normalized and normalized.issubset(ONLINE_CHANNELS):
                return True
            if "store" not in normalized and any("online" in c for c in normalized):
                return True
        return False

    def activate_coupon(self, coupon_id: str) -> str:
        url = f"{self.COUPONS_API}/v1/promotions/{coupon_id}/activation"
        return self._request("POST", url).text

    def deactivate_coupon(self, coupon_id: str) -> str:
        url = f"{self.COUPONS_API}/v1/promotions/{coupon_id}/activation"
        return self._request("DELETE", url).text