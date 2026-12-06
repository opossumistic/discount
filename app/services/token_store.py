from __future__ import annotations

import threading
from pathlib import Path


class TokenStore:
    """Persist rotating Lidl refresh tokens with a process-wide lock."""

    def __init__(self, path: Path, bootstrap: str = "") -> None:
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if bootstrap and not self.path.exists():
            self.write(bootstrap)
        elif bootstrap and self.path.exists() and not self.read():
            self.write(bootstrap)

    def read(self) -> str:
        with self._lock:
            if not self.path.exists():
                return ""
            return self.path.read_text(encoding="utf-8").strip()

    def write(self, token: str) -> None:
        with self._lock:
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(token.strip() + "\n", encoding="utf-8")
            tmp.chmod(0o600)
            tmp.replace(self.path)