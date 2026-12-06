from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.config import get_settings
from app.db import db_session, get_meta, init_db
from app.queries import SORT_ORDERS, query_matches
from app.services.art_id_store import ArtIdStore
from app.services.ean_map_store import EanMapStore
from app.services.off_client import lookup_ean
from app.services.purchase_stats import build_purchase_stats
from app.services.scan_catalog import build_scan_catalog
from app.services.sync import SyncService
from app.services.token_store import TokenStore
from app.template_filters import register_filters

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

settings = get_settings()
init_db(settings.database_path)
token_store = TokenStore(settings.token_file, bootstrap=settings.refresh_token)
ignore_store = ArtIdStore(settings.ignore_file)
watch_store = ArtIdStore(settings.watch_file)
ean_map_store = EanMapStore(settings.ean_map_file)
sync_service = SyncService(settings, token_store, ignore_store, watch_store)

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
register_filters(templates.env)

app = FastAPI(title="Lidl Discount Dashboard")
static_dir = BASE_DIR / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    source: str | None = Query(default=None),
    band: str | None = Query(default=None),
    inactive_only: bool = Query(default=False),
    sort: str = Query(default="frequency"),
) -> HTMLResponse:
    if sort not in SORT_ORDERS:
        sort = "frequency"
    with db_session(settings.database_path) as conn:
        matches = query_matches(
            conn,
            source=source or None,
            band=band or None,
            inactive_only=inactive_only,
            sort=sort,
        )
        last_sync = get_meta(conn, "last_sync")
        store_id = get_meta(conn, "store_id", settings.store_id)
        product_count = conn.execute(
            "SELECT COUNT(*) AS c FROM products WHERE ignored = 0"
        ).fetchone()["c"]
        offer_count = conn.execute("SELECT COUNT(*) AS c FROM offers").fetchone()["c"]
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
        has_token = bool(token_store.read() or settings.refresh_token)

        grouped: dict[str, list[Any]] = {}
        for row in matches:
            key = row["source"]
            grouped.setdefault(key, []).append(row)

    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "matches": matches,
            "grouped": grouped,
            "last_sync": last_sync,
            "store_id": store_id,
            "store_address": settings.store_address,
            "product_count": product_count,
            "offer_count": offer_count,
            "coupon_count": coupon_count,
            "coupon_match_count": coupon_match_count,
            "leaflet_count": leaflet_count,
            "has_token": has_token,
            "source": source or "",
            "band": band or "",
            "inactive_only": inactive_only,
            "sort": sort,
            "message": request.query_params.get("message"),
            "error": request.query_params.get("error"),
        },
    )


@app.get("/stats", response_class=HTMLResponse)
def purchase_stats(request: Request) -> HTMLResponse:
    with db_session(settings.database_path) as conn:
        stats = build_purchase_stats(conn)
        last_sync = get_meta(conn, "last_sync")
        store_id = get_meta(conn, "store_id", settings.store_id)
    return templates.TemplateResponse(
        request,
        "stats.html",
        {
            "stats": stats,
            "last_sync": last_sync,
            "store_id": store_id,
            "store_address": settings.store_address,
        },
    )


@app.get("/scan", response_class=HTMLResponse)
def scan_page(request: Request) -> HTMLResponse:
    store_id = None
    with db_session(settings.database_path) as conn:
        store_id = get_meta(conn, "store_id", settings.store_id)
    return templates.TemplateResponse(
        request,
        "scan.html",
        {
            "store_id": store_id,
            "store_address": settings.store_address,
        },
    )


@app.get("/api/catalog")
def api_catalog() -> JSONResponse:
    with db_session(settings.database_path) as conn:
        catalog = build_scan_catalog(conn)
    return JSONResponse(catalog)


@app.get("/api/ean-map")
def api_ean_map_get() -> JSONResponse:
    return JSONResponse({"map": ean_map_store.read()})


class EanMapBody(BaseModel):
    ean: str = Field(min_length=8, max_length=32)
    art_id: str = ""
    action: str = "add"


@app.post("/api/ean-map")
def api_ean_map_post(body: EanMapBody) -> JSONResponse:
    action = (body.action or "add").strip().lower()
    if action == "remove":
        ean_map_store.remove(body.ean)
    elif action == "add":
        art_id = body.art_id.strip()
        if not art_id:
            return JSONResponse({"ok": False, "error": "bad art_id"}, status_code=400)
        ean_map_store.set(body.ean, art_id)
    else:
        return JSONResponse({"ok": False, "error": "bad action"}, status_code=400)
    return JSONResponse({"ok": True, "map": ean_map_store.read()})


@app.get("/api/off/{ean}")
def api_off(ean: str) -> JSONResponse:
    return JSONResponse(lookup_ean(ean, timeout=settings.http_timeout))


@app.post("/sync")
def sync(
    store_id: str = Form(default=""),
) -> RedirectResponse:
    override = store_id.strip() or None
    with db_session(settings.database_path) as conn:
        result = sync_service.sync_all(conn, store_id_override=override)
    if result.get("ok"):
        warnings = result.get("warnings") or []
        msg = (
            f"Sync OK: {result.get('products', 0)} Produkte, "
            f"{result.get('coupon_offers', 0)} Coupons, "
            f"{result.get('leaflet_offers', 0)} Leaflet, "
            f"{result.get('matches', 0)} Angebote"
        )
        if warnings:
            msg += " | " + " · ".join(warnings)
        return RedirectResponse(url=f"/?message={_q(msg)}", status_code=303)
    return RedirectResponse(
        url=f"/?error={_q(result.get('error') or 'Sync fehlgeschlagen')}",
        status_code=303,
    )


@app.post("/rematch")
def rematch() -> RedirectResponse:
    with db_session(settings.database_path) as conn:
        ignored = sync_service._apply_ignores(conn)
        watched = sync_service._apply_watches(conn)
        n = sync_service._recompute_matches(conn)
    return RedirectResponse(
        url=f"/?message={_q(f'Matching neu: {n} Treffer ({ignored} ignores, {watched} watched)')}",
        status_code=303,
    )


@app.post("/activate/{offer_id}")
def activate(offer_id: int) -> RedirectResponse:
    try:
        with db_session(settings.database_path) as conn:
            result = sync_service.activate_coupon(conn, offer_id)
        if result.get("ok"):
            return RedirectResponse(
                url=f"/?message={_q('Coupon aktiviert')}",
                status_code=303,
            )
        return RedirectResponse(
            url=f"/?error={_q(result.get('error') or 'Aktivierung fehlgeschlagen')}",
            status_code=303,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Activate failed")
        return RedirectResponse(url=f"/?error={_q(str(exc))}", status_code=303)


@app.post("/ignore/{art_id}")
def ignore_product(art_id: str) -> RedirectResponse:
    with db_session(settings.database_path) as conn:
        sync_service.ignore_product(conn, art_id)
    return RedirectResponse(url=f"/?message={_q('Produkt ausgeblendet')}", status_code=303)


@app.post("/unignore/{art_id}")
def unignore_product(art_id: str) -> RedirectResponse:
    with db_session(settings.database_path) as conn:
        sync_service.unignore_product(conn, art_id)
    return RedirectResponse(url=f"/?message={_q('Produkt wieder aktiv')}", status_code=303)


@app.post("/watch/{art_id}")
def watch_product(art_id: str) -> RedirectResponse:
    with db_session(settings.database_path) as conn:
        sync_service.watch_product(conn, art_id)
    return RedirectResponse(
        url=f"/?message={_q('Produkt wird dauerhaft beobachtet')}",
        status_code=303,
    )


@app.post("/unwatch/{art_id}")
def unwatch_product(art_id: str) -> RedirectResponse:
    with db_session(settings.database_path) as conn:
        sync_service.unwatch_product(conn, art_id)
    return RedirectResponse(
        url=f"/?message={_q('Beobachtung beendet')}",
        status_code=303,
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _q(value: str) -> str:
    from urllib.parse import quote

    return quote(value)