"""The Vobank family profile: one file, ``vobank.conf``, for autopilot, fresh-web and arms.

``$CLAUDE_CONFIG_DIR/vobank.conf`` (or ``~/.claude/vobank.conf``), INI, one section per product::

    [fresh-web]
    region = de-DE    # inline comments after "#" or ";" are allowed
    render = off

A key is the product's environment variable without its prefix, in lower case: ``region`` is ``FRESH_WEB_REGION``.
Section names ignore case. Precedence: an environment variable > the profile > the built-in default, so the file never
overrides what a user set explicitly (an ``env`` block in ``.mcp.json`` still wins). There is no project-level file: a
cloned repository must not be able to loosen safety, so a relative ``CLAUDE_CONFIG_DIR`` reads no profile at all.

Never a crash and never a less safe value: a file that cannot be read or parsed, is not a regular file, is a link or
is too big is ignored as a whole with a note; a key the product does not read (secrets such as API keys and tokens are
never among them: they stay in the environment), a key with characters other than ASCII letters, digits, "_" and "-",
or a safety-weakening key from a file that other users can write (POSIX: the file or its folder not owned by the user,
or group/world-writable) is ignored with a note. The notes are for ``doctor``; the runtime only uses the values. This
file is copied unchanged into each Python product of the family (no cross-package dependency); its tests are copied
with it.
"""

from __future__ import annotations

import configparser
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, FrozenSet, List, Mapping, Optional

MAX_BYTES = 64 * 1024  # a profile is a few dozen lines; anything bigger is not one
_KEY = re.compile(r"[a-z0-9][a-z0-9_-]*\Z")
_SECRET = re.compile(r"(?:api_?key|token|secret|password|passwd)\Z")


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

    def from_file(self, env: Mapping[str, str]) -> Dict[str, str]:
        """The variables the profile actually decides: those it set and the environment does not."""
        return {k: v for k, v in self.sources.items() if k in self.values and k not in env}


def profile_path(env: Mapping[str, str]) -> Optional[Path]:
    """``$CLAUDE_CONFIG_DIR/vobank.conf``, else ``~/.claude/vobank.conf``; None for a relative CLAUDE_CONFIG_DIR (it
    would make the file depend on the current folder, often a cloned repository)."""
    base = (env.get("CLAUDE_CONFIG_DIR") or "").strip()
    if not base:
        return Path.home() / ".claude" / "vobank.conf"
    p = Path(base).expanduser()
    return p / "vobank.conf" if p.is_absolute() else None


def _others_can_write(st: os.stat_result, folder: Path) -> bool:
    """POSIX: the file or its folder is not the user's own, or its group or others may write it. Windows: no cheap
    stdlib ACL check, so False (a documented limit)."""
    if sys.platform.startswith("win") or not hasattr(os, "getuid"):
        return False
    try:
        dst = folder.stat()
    except OSError:
        return True
    uid = os.getuid()
    return any(s.st_uid != uid or s.st_mode & 0o022 for s in (st, dst))


def _read(p: Path, prof: Profile) -> Optional[tuple]:
    """(text, stat of the opened file) or None with a note. One open, never through a link; size and type are checked
    on the open file, and at most MAX_BYTES + 1 bytes are read."""
    try:
        if p.is_symlink():
            prof.notes.append(f"{p} is a symbolic link: ignored")
            return None
        if not os.path.lexists(p):
            return None
        # O_NONBLOCK: a FIFO named vobank.conf must not block the product's start (the type is checked right after)
        fd = os.open(str(p), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_BINARY", 0))
    except OSError as exc:
        prof.notes.append(f"{p} cannot be opened ({exc.strerror or exc}): ignored")
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            prof.notes.append(f"{p} is not a regular file: ignored")
            return None
        if st.st_size > MAX_BYTES:
            prof.notes.append(f"{p} is larger than {MAX_BYTES // 1024} KiB: ignored")
            return None
        data = os.read(fd, MAX_BYTES + 1)
    except OSError as exc:
        prof.notes.append(f"{p} cannot be read ({exc.strerror or exc}): ignored")
        return None
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        prof.notes.append(f"{p} is larger than {MAX_BYTES // 1024} KiB: ignored")
        return None
    try:
        return data.decode("utf-8-sig"), st
    except UnicodeDecodeError as exc:
        prof.notes.append(f"{p} cannot be read (not UTF-8: {exc.reason}): ignored")
        return None


def _line_numbers(text: str, section: str) -> Dict[str, int]:
    """The line of each key in *section* (any case) for "vobank.conf:12" in doctor; the last one wins, as in
    configparser. A key ends at the first "=" or ":", whichever comes first."""
    lines: Dict[str, int] = {}
    current = None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        head = re.split(r"\s[#;]", line, 1)[0].rstrip()  # "[arms]  # note": configparser allows the comment
        if head.startswith("[") and head.endswith("]"):
            current = head[1:-1].strip().lower()
        elif raw[:1].isspace():
            continue  # a continuation line, not a key
        elif current == section and line and line[0] not in "#;":
            cut = min((i for i in (line.find("="), line.find(":")) if i >= 0), default=-1)
            if cut > 0:
                lines[line[:cut].strip().lower()] = n
    return lines


def load(section: str, prefix: str, known: FrozenSet[str], weakening: FrozenSet[str],
         env: Optional[Mapping[str, str]] = None, path: Optional[Path] = None) -> Profile:
    """The *section* of the profile as environment variables ``prefix + KEY``.

    *known*: the variable names the product reads from the profile (never a secret); anything else is ignored with a
    note. *weakening*: names that can loosen safety, honoured only from a file no one else can write. *env* (default
    ``os.environ``) locates the file."""
    env = os.environ if env is None else env
    p = path or profile_path(env)
    prof = Profile(path=p)
    if p is None:
        prof.notes.append("CLAUDE_CONFIG_DIR is a relative path: no profile is read")
        return prof
    got = _read(p, prof)
    if got is None:
        return prof
    text, st = got
    parser = configparser.ConfigParser(interpolation=None, strict=False, default_section="\x00defaults",
                                       inline_comment_prefixes=("#", ";"))
    try:
        parser.read_string(text, source=str(p))
    except configparser.Error as exc:
        prof.notes.append(f"{p} does not parse ({str(exc).splitlines()[0]}): ignored")
        return prof
    if parser.defaults():
        prof.notes.append(f"{p} has a defaults section that would apply to every product: ignored")
        return prof
    if any(s.strip().lower() == "default" for s in parser.sections()):
        prof.notes.append(f"{p}: a [DEFAULT] section is not used (each product reads only its own section)")
    names = [s for s in parser.sections() if s.strip().lower() == section]
    if not names:
        return prof
    lines = _line_numbers(text, section)
    unsafe_file = _others_can_write(st, p.parent)
    for name_ in names:
        for key, value in parser.items(name_):
            k = key.strip().lower()
            where = f"{p.name}:{lines.get(k, '?')}"
            # ASCII first: str.lower() folds the Kelvin sign to "k" and upper() "ſ" to "S"
            name = prefix + k.upper().replace("-", "_") if key.strip().isascii() and _KEY.match(k) else ""
            shown = "".join(c if c.isprintable() else "?" for c in k[:40])  # never echo control characters
            if name not in known:
                if _SECRET.search(k.replace("-", "_")):
                    prof.notes.append(f"{where}: '{shown}' looks like a secret; secrets stay in the environment: ignored")
                else:
                    prof.notes.append(f"{where}: unknown key '{shown}' in [{section}]: ignored")
                continue
            if any(not c.isprintable() for c in value.strip()):
                prof.notes.append(f"{where}: '{k}' has a line break or another non-printable character in its value: ignored")
                continue
            if name in weakening and unsafe_file:
                prof.notes.append(f"{where}: '{k}' can weaken safety but other users can write {p.name} or its folder: "
                                  "ignored")
                continue
            prof.values[name] = value.strip().strip('"')
            prof.sources[name] = where
    return prof
