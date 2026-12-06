from __future__ import annotations

import threading
from pathlib import Path


class EanMapStore:
    """Persist EAN → art_id mappings (one `ean=art_id` per line)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("", encoding="utf-8")

    def read(self) -> dict[str, str]:
        with self._lock:
            return self._read_unlocked()

    def get(self, ean: str) -> str | None:
        ean = _normalize_ean(ean)
        if not ean:
            return None
        return self.read().get(ean)

    def set(self, ean: str, art_id: str) -> None:
        ean = _normalize_ean(ean)
        art_id = art_id.strip()
        if not ean or not art_id:
            return
        with self._lock:
            data = self._read_unlocked()
            data[ean] = art_id
            self._write_unlocked(data)

    def remove(self, ean: str) -> bool:
        ean = _normalize_ean(ean)
        if not ean:
            return False
        with self._lock:
            data = self._read_unlocked()
            if ean not in data:
                return False
            del data[ean]
            self._write_unlocked(data)
            return True

    def merge_from(self, other: Path) -> int:
        if not other.exists():
            return 0
        before = self.read()
        extra = _parse_file(other)
        merged = dict(before)
        merged.update(extra)
        added = len(merged) - len(before)
        if added or merged != before:
            with self._lock:
                self._write_unlocked(merged)
        return max(0, added)

    def _read_unlocked(self) -> dict[str, str]:
        return _parse_file(self.path)

    def _write_unlocked(self, data: dict[str, str]) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        lines = [f"{ean}={art_id}" for ean, art_id in sorted(data.items())]
        body = "\n".join(lines)
        if body:
            body += "\n"
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(self.path)


def _normalize_ean(value: str) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if not digits:
        return ""
    # Keep EAN-8 as-is; strip only absurd leading zeros beyond 13.
    if len(digits) > 13:
        digits = digits[-13:]
    while len(digits) > 8 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def _parse_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        ean, art_id = line.split("=", 1)
        ean = _normalize_ean(ean)
        art_id = art_id.strip()
        if ean and art_id:
            out[ean] = art_id
    return out
