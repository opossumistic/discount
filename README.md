# Lidl Discount Dashboard

Single-user Prototyp: Kaufhistorie (Lidl Plus, 6 Monate) gegen **Filial-Coupons** und **Filialangebote/Prospekt** matchen, nach Confidence sortieren, Coupons freischalten.

Stammfiliale: **Ivo-Hauptmann-Ring 1, 22159 Hamburg-Wandsbek** (`DE1266`). Nur In-Store — OnlineShop wird verworfen.

> Inoffizielle Lidl-Plus-APIs. Kann jederzeit brechen. Nur mit eigenem Account / eigener Verantwortung.

## Start

```bash
cp .env.example .env   # oder vorhandene .env nutzen
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Oder:

```bash
docker compose up --build
```

Dashboard: http://localhost:8000

## Auth (Belege + Coupon-Activate)

Selenium wird von Lidl/Akamai oft geblockt. Manual-Flow:

```bash
python -m scripts.auth
```

Script zeigt eine OAuth-URL → in **Chrome** öffnen → einloggen → Callback-URL
`com.lidlplus.app://callback?code=…` aus DevTools (Network, Preserve log) pasten.

Token landet in `data/refresh_token` (rotiert bei jedem Refresh — nicht teilen).

Ohne Token: Sync lädt trotzdem öffentliche Filialangebote; Belege/Coupons fehlen.

## Smoke test

```bash
python -m scripts.smoke_test
```

## Shared Hosting (Hetzner) via GitHub Actions

Wie Jobboard: **GHA synct → statisches HTML → SFTP**. Kein FastAPI auf dem Host.
Coupon-Activate nur lokal / in der Lidl-App.

**Remote Ignore / Watch:** SVG-Icon-Buttons → `ignore.php` / `watch.php` (`private/`). Add/Remove; Ignorierte in aufklappbarer Liste. Watch: dauerhaft matchen + oben priorisieren. Sync-Zeit in Europe/Berlin.

**Scan:** Button auf der Startseite öffnet ein Modal — Kamera/Barcode → OFF → Top‑3-Confirm → Historie-KPIs + Angebote/Alternativen. EAN→art_id via `ean.php` / `/api/ean-map`. Catalog: `catalog.json`.

**Stats:** `/stats` lokal bzw. `stats.html` remote — Ausgaben, Belege, Ø-Warenkorb, Monatsverlauf, Top-Produkte, Filialen.

**Remote-Filter:** Quelle / Confidence / Sortierung / nur inaktive Coupons laufen clientseitig (URL-Query bleibt teilbar).

### Secrets (Repo → Settings → Secrets)

| Secret | Inhalt |
|---|---|
| `LIDL_REFRESH_TOKEN` | Inhalt von `data/refresh_token` (Seed; Rotation via Actions-Cache) |
| `SFTP_HOST` | **identisch** Jobboard |
| `SFTP_PORT` | **identisch** Jobboard (`22`) |
| `SFTP_USERNAME` | **identisch** Jobboard |
| `SFTP_PASSWORD` | **identisch** Jobboard |
| `SFTP_REMOTE_PATH` | **`public_html/discount`** (Login-Root `/`, Webroot darunter; Ordner existiert bereits) |
| `LIDL_STORE_ID` | optional, Default `DE1266` |

Workflow: `.github/workflows/deploy.yml` — täglich 06:17 Europe/Berlin + Push auf `main` + manuell.
(GHA-Schedule kann Jobs zur vollen Stunde droppen; deshalb `:17`.)

Lokal Static testen:

```bash
python -m scripts.sync
python -m scripts.export_static
# → site/index.html, site/stats.html, site/scan.html, site/catalog.json
```

### Lokal (volle App inkl. Activate)

```bash
docker compose up --build
# oder: uvicorn app.main:app --port 8000
```

## Architektur

- `LidlClient` — OAuth, Tickets, In-Store-Coupons (+ Activate)
- `LeafletClient` — Store-Offers (`offers.lidlplus.com`) + Digital-Leaflet-Kampagnen
- Matching: Exact über `productIds`/`art_id`, sonst RapidFuzz; Bänder high/medium/low
- SQLite unter `data/discount.db`