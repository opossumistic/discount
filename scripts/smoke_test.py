#!/usr/bin/env python3
"""Smoke tests that do not require a Lidl account token."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.db import db_session, init_db
from app.services.leaflet_client import LeafletClient
from app.services.matching import match_product_to_offers, prepare_offer_for_match
from app.services.normalize import normalize_art_id, normalize_name
from app.services.sync import SyncService
from app.services.token_store import TokenStore


def test_normalize() -> None:
    assert normalize_name("Milka Weihnachtsmann 45g") == "milka weihnachtsmann"
    assert normalize_art_id("0008039") == "8039"
    print("normalize OK")


def test_matching_exact() -> None:
    product = {
        "art_id": "0008039",
        "name": "Milka Weihnachtsmann",
        "normalized_name": normalize_name("Milka Weihnachtsmann"),
    }
    offer = prepare_offer_for_match(
        {
            "id": "offer-1",
            "title": "Milka Weihnachtsmann",
            "brand": "MILKA",
            "productIds": ["0008039"],
            "_key": "leaflet:offer-1",
        }
    )
    matches = match_product_to_offers(product, [offer], min_score=55, top_n=3)
    assert matches and matches[0].score == 100
    assert "exact" in matches[0].reason
    print("exact match OK")


def test_leaflet_public_api() -> None:
    settings = get_settings()
    with LeafletClient(settings) as client:
        store = client.resolve_store_id()
        assert store and store.get("storeKey") == "DE1266", store
        offers = client.list_store_offers()
        assert isinstance(offers, list)
        print(f"store DE1266 OK, {len(offers)} store offers")
        groups = client.list_campaign_groups()
        assert isinstance(groups, list)
        print(f"campaign groups OK, {len(groups)} groups")


def test_leaflet_sync_without_token() -> None:
    settings = get_settings()
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(settings.database_path)
    token_store = TokenStore(settings.token_file)
    sync = SyncService(settings, token_store)
    with db_session(settings.database_path) as conn:
        result = sync.sync_all(conn)
    assert result["ok"] is True
    assert result["leaflet_offers"] > 0
    print(f"leaflet sync OK: {result}")


def main() -> int:
    test_normalize()
    test_matching_exact()
    test_leaflet_public_api()
    test_leaflet_sync_without_token()
    print("All smoke tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())