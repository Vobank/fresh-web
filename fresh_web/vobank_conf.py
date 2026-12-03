"""The Vobank family profile: one file, ``vobank.conf``, for autopilot, fresh-web and arms.

``$CLAUDE_CONFIG_DIR/vobank.conf`` (or ``~/.claude/vobank.conf``), INI, one section per product::

    [fresh-web]
    region = de-DE
    render = off

A key is the product's environment variable without its prefix, in lower case: ``region`` is ``FRESH_WEB_REGION``.
Precedence: an environment variable > the profile > the built-in default, so the file never overrides what a user set
explicitly (an ``env`` block in ``.mcp.json`` still wins). There is no project-level file: a cloned repository must
not be able to loosen safety.

Never a crash and never a less safe value: a file that cannot be read or parsed is ignored as a whole with a note;
an unknown key, a key that looks like a secret (secrets stay in the environment) or a safety-weakening key from a file
that other users can write (POSIX: not owned by the user, or group/world-writable) is ignored with a note. The notes
are for ``doctor``; the runtime only uses the values. This file is copied unchanged into each Python product of the
family (no cross-package dependency); its tests are copied with it.
"""

from __future__ import annotations

import configparser
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, FrozenSet, List, Mapping, Optional

MAX_BYTES = 64 * 1024  # a profile is a few dozen lines; anything bigger is not one
_SECRET_WORDS = ("key", "token", "secret", "password", "passwd")


@dataclass
class Profile:
    """What a product takes from the profile: environment-variable values and where each came from."""

    path: Optional[Path] = None
    values: Dict[str, str] = field(default_factory=dict)  # FRESH_WEB_REGION -> "de-DE"
    sources: Dict[str, str] = field(default_factory=dict)  # FRESH_WEB_REGION -> "vobank.conf:3"
    notes: List[str] = field(default_factory=list)

    def merged(self, env: Mapping[str, str]) -> Dict[str, str]:
        """*env* over the profile: an environment variable that is set (even to "") always wins."""
        out = dict(self.values)
        out.update(env)
        return out


def profile_path(env: Mapping[str, str]) -> Path:
    """``$CLAUDE_CONFIG_DIR/vobank.conf``, else ``~/.claude/vobank.conf``."""
    base = (env.get("CLAUDE_CONFIG_DIR") or "").strip()
    return (Path(base).expanduser() if base else Path.home() / ".claude") / "vobank.conf"


def _others_can_write(path: Path) -> bool:
    """POSIX: the file is not the user's own, or its group or others may write it. Windows: no cheap stdlib ACL check,
    so False (a documented limit)."""
    if sys.platform.startswith("win") or not hasattr(os, "getuid"):
        return False
    try:
        st = path.stat()
    except OSError:
        return True
    return st.st_uid != os.getuid() or bool(st.st_mode & 0o022)


def _line_numbers(text: str, section: str) -> Dict[str, int]:
    """The line of each key in *section* (for "vobank.conf:12" in doctor); the last one wins, as in configparser."""
    lines: Dict[str, int] = {}
    current = None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip().lower()
        elif current == section and line and line[0] not in "#;":
            for sep in ("=", ":"):
                if sep in line:
                    lines[line.split(sep, 1)[0].strip().lower()] = n
                    break
    return lines


def load(section: str, prefix: str, known: FrozenSet[str], weakening: FrozenSet[str],
         env: Optional[Mapping[str, str]] = None, path: Optional[Path] = None) -> Profile:
    """The *section* of the profile as environment variables ``prefix + KEY``.

    *known*: the variable names the product reads; anything else is ignored with a note. *weakening*: names that can
    loosen safety, honoured only from a file no one else can write. *env* (default ``os.environ``) locates the file."""
    env = os.environ if env is None else env
    prof = Profile(path=path or profile_path(env))
    p = prof.path
    try:
        if p.is_symlink():
            prof.notes.append(f"{p} is a symbolic link: ignored")
            return prof
        if not p.is_file():
            return prof
        if p.stat().st_size > MAX_BYTES:
            prof.notes.append(f"{p} is larger than {MAX_BYTES // 1024} KiB: ignored")
            return prof
        text = p.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        prof.notes.append(f"{p} cannot be read ({exc}): ignored")
        return prof
    parser = configparser.ConfigParser(interpolation=None, strict=False, default_section="\x00none")
    try:
        parser.read_string(text, source=str(p))
    except configparser.Error as exc:
        prof.notes.append(f"{p} does not parse ({str(exc).splitlines()[0]}): ignored")
        return prof
    if not parser.has_section(section):
        return prof
    lines = _line_numbers(text, section)
    unsafe_file = _others_can_write(p)
    for key, value in parser.items(section):
        name = prefix + key.strip().upper().replace("-", "_")
        where = f"{p.name}:{lines.get(key.lower(), '?')}"
        if any(w in key.lower() for w in _SECRET_WORDS):
            prof.notes.append(f"{where}: '{key}' looks like a secret; secrets stay in the environment: ignored")
            continue
        if name not in known:
            prof.notes.append(f"{where}: unknown key '{key}' in [{section}]: ignored")
            continue
        if name in weakening and unsafe_file:
            prof.notes.append(f"{where}: '{key}' can weaken safety but other users can write {p.name}: ignored")
            continue
        prof.values[name] = value.strip().strip('"')
        prof.sources[name] = where
    return prof
