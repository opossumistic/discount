#!/usr/bin/env python3
"""Render a read-only static dashboard into site/ for shared-hosting deploy."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jinja2 import Environment, FileSystemLoader, select_autoescape

import json

from app.config import get_settings
from app.db import db_session, get_meta, init_db
from app.queries import query_matches
from app.services.art_id_store import ArtIdStore
from app.services.offer_links import coupon_app_url
from app.services.purchase_stats import build_purchase_stats
from app.services.scan_catalog import build_scan_catalog
from app.services.sync import SyncService
from app.services.token_store import TokenStore
from app.template_filters import register_filters


def _refresh_coupon_urls(conn) -> int:
    """Rewrite coupon URLs to Lidl Plus detail links from stored raw_json."""
    updated = 0
    rows = conn.execute(
        "SELECT id, raw_json FROM offers WHERE source = 'coupon'"
    ).fetchall()
    for row in rows:
        try:
            raw = json.loads(row["raw_json"])
        except json.JSONDecodeError:
            continue
        url = coupon_app_url(raw if isinstance(raw, dict) else None)
        conn.execute("UPDATE offers SET url = ? WHERE id = ?", (url, row["id"]))
        updated += 1
    return updated


def main() -> int:
    settings = get_settings()
    init_db(settings.database_path)
    out_dir = ROOT / "site"
    out_dir.mkdir(parents=True, exist_ok=True)
    sync = SyncService(
        settings,
        TokenStore(settings.token_file, bootstrap=settings.refresh_token),
        ArtIdStore(settings.ignore_file),
        ArtIdStore(settings.watch_file),
    )

    with db_session(settings.database_path) as conn:
        sync.refresh_prices_from_stored_receipts(conn)
        _refresh_coupon_urls(conn)
        matches = query_matches(
            conn,
            source=None,
            band=None,
            inactive_only=False,
            sort="frequency",
        )
        stats = build_purchase_stats(conn)
        last_sync = get_meta(conn, "last_sync")
        store_id = get_meta(conn, "store_id", settings.store_id)
        product_count = conn.execute(
            "SELECT COUNT(*) AS c FROM products WHERE ignored = 0"
        ).fetchone()["c"]
        coupon_count = conn.execute(
            "SELECT COUNT(*) AS c FROM offers WHERE source = 'coupon'"
        ).fetchone()["c"]
        coupon_match_count = conn.execute(
            """
            SELECT COUNT(*) AS c FROM matches m
            JOIN offers o ON o.id = m.offer_id
            WHERE o.source = 'coupon'
            """
        ).fetchone()["c"]
        leaflet_count = conn.execute(
            "SELECT COUNT(*) AS c FROM offers WHERE source = 'leaflet'"
        ).fetchone()["c"]
        catalog = build_scan_catalog(conn)

        grouped: dict[str, list] = {}
        for row in matches:
            grouped.setdefault(row["source"], []).append(row)

    env = Environment(
        loader=FileSystemLoader(str(ROOT / "app" / "templates")),
        autoescape=select_autoescape(["html", "xml"]),
    )
    register_filters(env)
    common = {
        "last_sync": last_sync,
        "store_id": store_id,
        "store_address": settings.store_address,
    }
    index_html = env.get_template("static.html").render(
        matches=matches,
        grouped=grouped,
        product_count=product_count,
        coupon_count=coupon_count,
        coupon_match_count=coupon_match_count,
        leaflet_count=leaflet_count,
        **common,
    )
    stats_html = env.get_template("static_stats.html").render(stats=stats, **common)
    scan_html = env.get_template("static_scan.html").render(**common)

    (out_dir / "index.html").write_text(index_html, encoding="utf-8")
    (out_dir / "stats.html").write_text(stats_html, encoding="utf-8")
    (out_dir / "scan.html").write_text(scan_html, encoding="utf-8")
    shutil.copy2(ROOT / "app" / "static" / "style.css", out_dir / "style.css")
    shutil.copy2(ROOT / "app" / "static" / "favicon.svg", out_dir / "favicon.svg")
    shutil.copy2(ROOT / "app" / "static" / "scan.js", out_dir / "scan.js")

    # Site root — avoid nested site/data/ (SFTP/hosting often 404s that path).
    (out_dir / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    hosting = ROOT / "hosting"
    shutil.copy2(hosting / "ignore.php", out_dir / "ignore.php")
    shutil.copy2(hosting / "watch.php", out_dir / "watch.php")
    shutil.copy2(hosting / "ean.php", out_dir / "ean.php")
    private = out_dir / "private"
    private.mkdir(parents=True, exist_ok=True)
    shutil.copy2(hosting / "private" / ".htaccess", private / ".htaccess")
    shutil.copy2(
        hosting / "private" / "dispatch-gha.php",
        private / "dispatch-gha.php",
    )
    # Do not ship ignore/watch/ean_map/token — live files on the host must survive deploys.

    print(
        f"Wrote {out_dir / 'index.html'} ({len(matches)} matches), "
        f"{out_dir / 'stats.html'}, {out_dir / 'scan.html'}, "
        f"catalog ({len(catalog['products'])} products / {len(catalog['offers'])} offers), "
        f"ignore.php, watch.php, ean.php, private/dispatch-gha.php"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
