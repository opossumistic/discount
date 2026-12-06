from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    store_id TEXT,
    store_name TEXT,
    total TEXT,
    raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    art_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    last_bought TEXT,
    buy_count INTEGER NOT NULL DEFAULT 0,
    ignored INTEGER NOT NULL DEFAULT 0,
    watched INTEGER NOT NULL DEFAULT 0,
    last_price REAL,
    min_price REAL
);

CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    brand TEXT,
    image TEXT,
    url TEXT,
    offer_price REAL,
    list_price REAL,
    savings_amount REAL,
    savings_pct REAL,
    valid_from TEXT,
    valid_to TEXT,
    is_activated INTEGER NOT NULL DEFAULT 0,
    section TEXT,
    campaign TEXT,
    store_scope TEXT,
    product_ids_json TEXT,
    raw_json TEXT NOT NULL,
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_art_id TEXT NOT NULL,
    offer_id INTEGER NOT NULL,
    score REAL NOT NULL,
    band TEXT NOT NULL,
    reason TEXT NOT NULL,
    FOREIGN KEY(product_art_id) REFERENCES products(art_id),
    FOREIGN KEY(offer_id) REFERENCES offers(id)
);

CREATE INDEX IF NOT EXISTS idx_matches_score ON matches(score DESC);
CREATE INDEX IF NOT EXISTS idx_offers_source ON offers(source);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    offer_cols = {row[1] for row in conn.execute("PRAGMA table_info(offers)")}
    if "url" not in offer_cols:
        conn.execute("ALTER TABLE offers ADD COLUMN url TEXT")
    if "savings_amount" not in offer_cols:
        conn.execute("ALTER TABLE offers ADD COLUMN savings_amount REAL")
    if "savings_pct" not in offer_cols:
        conn.execute("ALTER TABLE offers ADD COLUMN savings_pct REAL")
    if "offer_price" not in offer_cols:
        conn.execute("ALTER TABLE offers ADD COLUMN offer_price REAL")
    if "list_price" not in offer_cols:
        conn.execute("ALTER TABLE offers ADD COLUMN list_price REAL")
    _backfill_offer_prices(conn)

    product_cols = {row[1] for row in conn.execute("PRAGMA table_info(products)")}
    if "watched" not in product_cols:
        conn.execute(
            "ALTER TABLE products ADD COLUMN watched INTEGER NOT NULL DEFAULT 0"
        )
    if "last_price" not in product_cols:
        conn.execute("ALTER TABLE products ADD COLUMN last_price REAL")
    if "min_price" not in product_cols:
        conn.execute("ALTER TABLE products ADD COLUMN min_price REAL")


def _backfill_offer_prices(conn: sqlite3.Connection) -> None:
    """Fill offer/list prices from stored raw_json without a full Lidl sync."""
    from app.services.savings import extract_price_info

    rows = conn.execute(
        """
        SELECT id, raw_json, offer_price, list_price, savings_amount, savings_pct
        FROM offers
        WHERE offer_price IS NULL OR list_price IS NULL
           OR savings_amount IS NULL OR savings_pct IS NULL
        """
    ).fetchall()
    for row in rows:
        try:
            raw = json.loads(row["raw_json"])
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        info = extract_price_info(raw)
        offer_price = row["offer_price"] if row["offer_price"] is not None else info["offer_price"]
        list_price = row["list_price"] if row["list_price"] is not None else info["list_price"]
        savings_amount = (
            row["savings_amount"] if row["savings_amount"] is not None else info["savings_amount"]
        )
        savings_pct = (
            row["savings_pct"] if row["savings_pct"] is not None else info["savings_pct"]
        )
        if (
            offer_price == row["offer_price"]
            and list_price == row["list_price"]
            and savings_amount == row["savings_amount"]
            and savings_pct == row["savings_pct"]
        ):
            continue
        conn.execute(
            """
            UPDATE offers
            SET offer_price = ?, list_price = ?, savings_amount = ?, savings_pct = ?
            WHERE id = ?
            """,
            (offer_price, list_price, savings_amount, savings_pct, row["id"]),
        )


@contextmanager
def db_session(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)