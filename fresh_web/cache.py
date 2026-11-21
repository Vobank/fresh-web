"""Small on-disk JSON cache with per-read TTL, atomic writes and size-bounded pruning."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("fresh_web.cache")

_PRUNE_EVERY = 50
_MAX_AGE = 7 * 86400


class DiskCache:
    """Stores JSON-serialisable values under ``<dir>/<namespace>/<sha256>.json``.

    Errors never propagate: a broken cache simply behaves like a miss.
    """

    def __init__(self, directory: Optional[Path], enabled: bool = True, max_mb: int = 200) -> None:
        self.directory = directory
        self.enabled = bool(enabled and directory)
        self.max_bytes = max_mb * 1024 * 1024
        self._writes = 0
        self._lock = threading.Lock()

    def _path(self, namespace: str, key: str) -> Path:
        digest = hashlib.sha256(f"{namespace}\n{key}".encode("utf-8")).hexdigest()
        assert self.directory is not None
        return self.directory / namespace / f"{digest[:40]}.json"

    def get(self, namespace: str, key: str, ttl: float) -> Optional[Any]:
        if not self.enabled or ttl <= 0:
            return None
        path = self._path(namespace, key)
        try:
            with path.open("r", encoding="utf-8") as fh:
                record = json.load(fh)
            if not isinstance(record, dict) or record.get("k") != key:
                return None
            if time.time() - float(record.get("t", 0)) > ttl:
                return None
            return record.get("v")
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError) as exc:
            log.debug("cache read failed for %s: %s", path, exc)
            return None

    def set(self, namespace: str, key: str, value: Any) -> None:
        if not self.enabled:
            return
        path = self._path(namespace, key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(str(self.directory), 0o700)
            except OSError:
                pass
            data = json.dumps({"k": key, "t": time.time(), "v": value}, ensure_ascii=False)
            fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(data)
                os.replace(tmp, str(path))
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except (OSError, TypeError, ValueError) as exc:
            log.debug("cache write failed for %s: %s", path, exc)
            return
        with self._lock:
            self._writes += 1
            due = self._writes % _PRUNE_EVERY == 1
        if due:
            self.prune()

    def prune(self) -> None:
        """Delete entries older than a week, then oldest entries until under the size cap."""
        if not self.enabled or self.directory is None or not self.directory.exists():
            return
        now = time.time()
        files = []
        total = 0
        for path in self.directory.rglob("*.json"):
            try:
                st = path.stat()
            except OSError:
                continue
            if now - st.st_mtime > _MAX_AGE:
                self._unlink(path)
                continue
            files.append((st.st_mtime, st.st_size, path))
            total += st.st_size
        files.sort()
        for _mtime, size, path in files:
            if total <= self.max_bytes:
                break
            self._unlink(path)
            total -= size

    def clear(self) -> int:
        removed = 0
        if self.directory is None or not self.directory.exists():
            return 0
        for path in self.directory.rglob("*.json"):
            if self._unlink(path):
                removed += 1
        return removed

    @staticmethod
    def _unlink(path: Path) -> bool:
        try:
            path.unlink()
            return True
        except OSError:
            return False
