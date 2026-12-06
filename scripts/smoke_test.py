#!/usr/bin/env python3
"""Smoke tests that do not require a Lidl account token."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.db import db_session, init_db
from app.services.ean_map_store import EanMapStore
from app.services.leaflet_client import LeafletClient
from app.services.matching import match_product_to_offers, prepare_offer_for_match
from app.services.normalize import normalize_art_id, normalize_name
from app.services.off_client import lookup_ean
from app.services.scan_catalog import build_scan_catalog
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


def test_ean_map_and_catalog() -> None:
    settings = get_settings()
    store = EanMapStore(settings.ean_map_file)
    store.set("20011581", "135167")
    store.set("4056489666448", "172794")
    assert store.get("20011581") == "135167"
    assert store.get("00020011581") == "135167"
    assert store.get("4056489666448") == "172794"

    init_db(settings.database_path)
    with db_session(settings.database_path) as conn:
        catalog = build_scan_catalog(conn)
    assert "products" in catalog and "offers" in catalog
    print(
        f"ean_map OK ({len(store.read())} entries), "
        f"catalog OK ({len(catalog['products'])} products / {len(catalog['offers'])} offers)"
    )


def test_off_sample_eans() -> None:
    gouda = lookup_ean("20011581")
    assert gouda.get("ok"), gouda
    assert "gouda" in (gouda.get("name") or "").lower() or "gouda" in (
        gouda.get("query") or ""
    ).lower(), gouda

    salami = lookup_ean("4056489666448")
    assert salami.get("ok"), salami
    assert "salami" in (salami.get("name") or "").lower(), salami
    print(f"OFF OK: {gouda['query']} · {salami['query']}")


def main() -> int:
    test_normalize()
    test_matching_exact()
    test_leaflet_public_api()
    test_leaflet_sync_without_token()
    test_ean_map_and_catalog()
    test_off_sample_eans()
    print("All smoke tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())