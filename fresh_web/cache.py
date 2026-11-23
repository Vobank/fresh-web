"""Small on-disk JSON cache with per-read TTL, atomic writes and size-bounded pruning.

The cache only ever touches files it created: ``<dir>/<namespace>/<40 hex>.json`` plus a marker file in ``<dir>``.
A configured directory that is non-empty and carries no marker (a home folder, a project) is refused, symlinks and
junctions are never followed, and nothing deeper than the namespace level is looked at. On POSIX the directory and
the namespace directories must belong to the current user and not be writable by group or others.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Optional, Tuple

log = logging.getLogger("fresh_web.cache")

_PRUNE_EVERY = 50
_MAX_AGE = 7 * 86400

MARKER_NAME = ".fresh-web-cache"
_MARKER_TEXT = "fresh-web cache v1 - only <namespace>/<40 hex>.json files in this directory are managed by fresh-web\n"
_NS_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_FILE_RE = re.compile(r"[0-9a-f]{40}\.json")
_TMP_RE = re.compile(r"\.tmp-.*\.json")
_getuid = getattr(os, "getuid", None)  # None on Windows, where directory ACLs decide instead of owner and mode bits
_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: symlinks, junctions, mount points


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def _lstat(path: Any) -> Optional[os.stat_result]:
    try:
        return os.lstat(str(path))
    except OSError:
        return None


def _real_dir(path: Any) -> bool:
    st = _lstat(path)
    return st is not None and stat.S_ISDIR(st.st_mode) and not _is_link(st)


def _real_file(path: Any) -> bool:
    st = _lstat(path)
    return st is not None and stat.S_ISREG(st.st_mode) and not _is_link(st)


def _trusted(st: os.stat_result) -> bool:
    """POSIX: owned by the current user and not writable by group or others (always True without POSIX owners)."""
    if _getuid is None:
        return True
    return st.st_uid == _getuid() and not st.st_mode & 0o022


def _trusted_dir(path: Any) -> bool:
    """A real directory that :func:`_trusted` accepts. One of ours that is merely group/world-writable (a umask of
    002) is tightened to 0700 first; one owned by somebody else never is."""
    st = _lstat(path)
    if st is None or not stat.S_ISDIR(st.st_mode) or _is_link(st):
        return False
    if _trusted(st):
        return True
    if _getuid is None or st.st_uid != _getuid():
        return False
    try:
        os.chmod(str(path), 0o700)
    except OSError:
        return False
    st = _lstat(path)
    return st is not None and stat.S_ISDIR(st.st_mode) and not _is_link(st) and _trusted(st)


def _has_marker(directory: Path) -> bool:
    marker = directory / MARKER_NAME
    if not _real_file(marker):
        return False
    try:
        with marker.open("r", encoding="utf-8") as fh:
            text = fh.read(300)
        # A prefix is accepted: another thread or process may be in the middle of creating the marker.
        return _MARKER_TEXT.startswith(text)
    except (OSError, ValueError):
        return False


def _write_marker(directory: Path) -> None:
    """Create the marker without ever truncating an existing one (O_EXCL); losing the race is fine."""
    try:
        fd = os.open(str(directory / MARKER_NAME), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(_MARKER_TEXT)


def _looks_like_ours(directory: Path) -> bool:
    """True when every entry is a namespace dir holding only cache-named files (a cache from before markers)."""
    try:
        with os.scandir(str(directory)) as it:
            for entry in it:
                if not _NS_RE.fullmatch(entry.name) or not _trusted_dir(entry.path):
                    return False
                with os.scandir(entry.path) as inner:
                    for e in inner:
                        if not (_FILE_RE.fullmatch(e.name) or _TMP_RE.fullmatch(e.name)) or not _real_file(e.path):
                            return False
    except OSError:
        return False
    return True


def vet_directory(directory: Path) -> Optional[str]:
    """None when the cache may use ``directory``; otherwise the reason it must not."""
    st = _lstat(directory)
    if st is None:
        return None  # will be created, with a marker
    if not stat.S_ISDIR(st.st_mode) or _is_link(st):
        return "is not a plain directory (symlink, junction or file)"
    if not _trusted_dir(directory):
        return "is not owned by the current user or can be written by others"
    if _has_marker(directory):
        return None
    try:
        with os.scandir(str(directory)) as it:
            empty = next(it, None) is None
    except OSError as exc:
        return f"cannot be listed ({exc.__class__.__name__})"
    if empty:
        return None
    if _looks_like_ours(directory):
        try:  # a cache from before markers: mark it, so that prune and clear-cache manage it from now on
            _write_marker(directory)
        except OSError:
            pass
        return None
    return f"is not empty and has no {MARKER_NAME} marker, so it was not created by fresh-web"


def choose_cache_dir(configured: Optional[Path], default: Optional[Path]) -> Tuple[Optional[Path], str]:
    """The directory to use and a note ('' when there is nothing to say).

    A refused configured directory falls back to the per-user default.
    """
    if configured is None:
        return None, ""
    reason = vet_directory(configured)
    if reason is None:
        return configured, ""
    note = f"FRESH_WEB_CACHE_DIR {configured} {reason}; not used"
    if default is not None and default != configured and vet_directory(default) is None:
        return default, f"{note}; using {default}"
    return None, f"{note}; cache disabled"


class DiskCache:
    """Stores JSON-serialisable values under ``<dir>/<namespace>/<sha256>.json``.

    Errors never propagate: a broken cache simply behaves like a miss.
    """

    def __init__(self, directory: Optional[Path], enabled: bool = True, max_mb: int = 200) -> None:
        self.directory = directory
        self.enabled = bool(enabled and directory)
        self.refusal: Optional[str] = None
        if self.enabled:
            assert directory is not None
            self.refusal = vet_directory(directory)
            if self.refusal:
                log.warning("cache directory %s %s; cache disabled", directory, self.refusal)
                self.enabled = False
        self.max_bytes = max_mb * 1024 * 1024
        self._writes = 0
        self._lock = threading.Lock()

    def _path(self, namespace: str, key: str) -> Path:
        digest = hashlib.sha256(f"{namespace}\n{key}".encode("utf-8")).hexdigest()
        assert self.directory is not None
        return self.directory / namespace / f"{digest[:40]}.json"

    def get(self, namespace: str, key: str, ttl: float) -> Optional[Any]:
        if not self.enabled or ttl <= 0 or not _NS_RE.fullmatch(namespace):
            return None
        path = self._path(namespace, key)
        if not _real_dir(path.parent):
            return None
        try:
            if not _real_file(path):
                return None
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
        if not self.enabled or not _NS_RE.fullmatch(namespace):
            return
        path = self._path(namespace, key)
        try:
            assert self.directory is not None
            with self._lock:  # vet, marker and directory creation happen one thread at a time
                if vet_directory(self.directory) is not None:
                    return
                if not _has_marker(self.directory) and _real_dir(self.directory):
                    _write_marker(self.directory)  # marker first, so a half-built cache never looks foreign
                path.parent.mkdir(parents=True, exist_ok=True)
                if not _real_dir(self.directory) or not _trusted_dir(path.parent):
                    return
                if not _has_marker(self.directory):
                    _write_marker(self.directory)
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

    def _entries(self) -> Iterator[Tuple[Path, os.stat_result]]:
        """The cache's own files: ``<dir>/<namespace>/<40 hex>.json`` as regular files, never links, never deeper."""
        directory = self.directory
        if directory is None or not _has_marker(directory) or not _real_dir(directory):
            return
        try:
            with os.scandir(str(directory)) as it:
                namespaces = [e.path for e in it if _NS_RE.fullmatch(e.name)]
        except OSError:
            return
        for ns in namespaces:
            if not _trusted_dir(ns):
                continue
            try:
                with os.scandir(ns) as it2:
                    names = [e.path for e in it2 if _FILE_RE.fullmatch(e.name)]
            except OSError:
                continue
            for fp in names:
                st = _lstat(fp)
                if st is not None and stat.S_ISREG(st.st_mode) and not _is_link(st):
                    yield Path(fp), st

    def prune(self) -> None:
        """Delete entries older than a week, then oldest entries until under the size cap."""
        if not self.enabled:
            return
        now = time.time()
        files = []
        total = 0
        for path, st in list(self._entries()):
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
        for path, _st in list(self._entries()):
            if self._unlink(path):
                removed += 1
        return removed

    @staticmethod
    def _unlink(path: Path) -> bool:
        """Delete one entry. Where possible through a descriptor of its namespace directory opened without following
        a link and checked after opening, so swapping the directory for a symlink between listing and deleting
        cannot redirect the unlink; elsewhere the directory is re-checked right before."""
        try:
            nofollow = getattr(os, "O_NOFOLLOW", 0)
            directory = getattr(os, "O_DIRECTORY", 0)
            if nofollow and directory and os.unlink in os.supports_dir_fd:
                fd = os.open(str(path.parent), os.O_RDONLY | directory | nofollow)
                try:
                    st = os.fstat(fd)
                    if not stat.S_ISDIR(st.st_mode) or not _trusted(st):
                        return False
                    os.unlink(path.name, dir_fd=fd)
                    return True
                finally:
                    os.close(fd)
            st = _lstat(path.parent)
            if st is None or not stat.S_ISDIR(st.st_mode) or _is_link(st) or not _trusted(st):
                return False
            path.unlink()
            return True
        except OSError:
            return False
