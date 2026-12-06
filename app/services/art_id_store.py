from __future__ import annotations

import threading
from pathlib import Path


class ArtIdStore:
    """Persist a set of product art_ids (one per line) for local + remote sync."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("", encoding="utf-8")

    def read(self) -> set[str]:
        with self._lock:
            if not self.path.exists():
                return set()
            ids: set[str] = set()
            for line in self.path.read_text(encoding="utf-8").splitlines():
                art_id = line.strip()
                if art_id and not art_id.startswith("#"):
                    ids.add(art_id)
            return ids

    def add(self, art_id: str) -> None:
        art_id = art_id.strip()
        if not art_id:
            return
        with self._lock:
            current = self._read_unlocked()
            if art_id in current:
                return
            current.add(art_id)
            self._write_unlocked(current)

    def remove(self, art_id: str) -> bool:
        art_id = art_id.strip()
        if not art_id:
            return False
        with self._lock:
            current = self._read_unlocked()
            if art_id not in current:
                return False
            current.discard(art_id)
            self._write_unlocked(current)
            return True

    def merge_from(self, other: Path) -> int:
        if not other.exists():
            return 0
        before = self.read()
        extra: set[str] = set()
        for line in other.read_text(encoding="utf-8").splitlines():
            art_id = line.strip()
            if art_id and not art_id.startswith("#"):
                extra.add(art_id)
        merged = before | extra
        added = len(merged) - len(before)
        if added:
            with self._lock:
                self._write_unlocked(merged)
        return added

    def _read_unlocked(self) -> set[str]:
        if not self.path.exists():
            return set()
        ids: set[str] = set()
        for line in self.path.read_text(encoding="utf-8").splitlines():
            art_id = line.strip()
            if art_id and not art_id.startswith("#"):
                ids.add(art_id)
        return ids

    def _write_unlocked(self, ids: set[str]) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        body = "\n".join(sorted(ids))
        if body:
            body += "\n"
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(self.path)
