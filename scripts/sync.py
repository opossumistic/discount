#!/usr/bin/env python3
"""Headless sync for cron / CI.

Usage:
  python -m scripts.sync
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.db import db_session, init_db
from app.services.art_id_store import ArtIdStore
from app.services.sync import SyncService
from app.services.token_store import TokenStore


def main() -> int:
    settings = get_settings()
    init_db(settings.database_path)
    token_store = TokenStore(settings.token_file, bootstrap=settings.refresh_token)
    ignore_store = ArtIdStore(settings.ignore_file)
    watch_store = ArtIdStore(settings.watch_file)
    sync = SyncService(settings, token_store, ignore_store, watch_store)
    with db_session(settings.database_path) as conn:
        result = sync.sync_all(conn)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
