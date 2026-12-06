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

from app.config import get_settings
from app.db import db_session, get_meta, init_db
from app.queries import query_matches
from app.services.art_id_store import ArtIdStore
from app.services.purchase_stats import build_purchase_stats
from app.services.sync import SyncService
from app.services.token_store import TokenStore
from app.template_filters import register_filters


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
        leaflet_count = conn.execute(
            "SELECT COUNT(*) AS c FROM offers WHERE source = 'leaflet'"
        ).fetchone()["c"]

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
        leaflet_count=leaflet_count,
        **common,
    )
    stats_html = env.get_template("static_stats.html").render(stats=stats, **common)

    (out_dir / "index.html").write_text(index_html, encoding="utf-8")
    (out_dir / "stats.html").write_text(stats_html, encoding="utf-8")
    shutil.copy2(ROOT / "app" / "static" / "style.css", out_dir / "style.css")
    shutil.copy2(ROOT / "app" / "static" / "favicon.svg", out_dir / "favicon.svg")

    hosting = ROOT / "hosting"
    shutil.copy2(hosting / "ignore.php", out_dir / "ignore.php")
    shutil.copy2(hosting / "watch.php", out_dir / "watch.php")
    private = out_dir / "private"
    private.mkdir(parents=True, exist_ok=True)
    shutil.copy2(hosting / "private" / ".htaccess", private / ".htaccess")
    # Do not ship ignore/watch lists — live files on the host must survive deploys.

    print(
        f"Wrote {out_dir / 'index.html'} ({len(matches)} matches), "
        f"{out_dir / 'stats.html'}, ignore.php, watch.php"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
