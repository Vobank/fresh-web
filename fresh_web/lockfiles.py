"""Bounded, dependency-free parsers for dependency manifests and lockfiles.

Only package names and exact versions that pass strict per-ecosystem patterns leave this module, so a file that
is not really a lockfile (or a hostile one) cannot smuggle arbitrary text into the registry and OSV.dev queries.

Supported: ``requirements*.txt`` / ``constraints*.txt``, ``pyproject.toml`` (PEP 621, PEP 735 groups, Poetry),
``poetry.lock``, ``uv.lock``, ``Pipfile.lock``, ``package-lock.json`` / ``npm-shrinkwrap.json``, ``Cargo.lock``,
``go.sum`` (with ``go.mod`` when it sits next to it).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

PYPI, NPM, CRATES, GO = "PyPI", "npm", "crates.io", "Go"
ECOSYSTEMS = (PYPI, NPM, CRATES, GO)

MAX_FILE_BYTES = 10_000_000   # package-lock.json of a large monorepo is a few MB
MAX_TOTAL_BYTES = 25_000_000
MAX_PACKAGES = 5000
MAX_FILES = 24

_PYPI_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?$")
_PYPI_VERSION = re.compile(r"^[0-9][0-9A-Za-z.+!_-]{0,63}$")
_NPM_NAME = re.compile(r"^(?:@[A-Za-z0-9][A-Za-z0-9._~-]{0,100}/)?[A-Za-z0-9._~-][A-Za-z0-9._~-]{0,180}$")
_SEMVER = re.compile(r"^\d{1,9}\.\d{1,9}\.\d{1,9}(?:-[0-9A-Za-z.-]{1,64})?(?:\+[0-9A-Za-z.-]{1,64})?$")
_CRATE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_GO_MODULE = re.compile(r"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/[A-Za-z0-9._~+-]+){0,20}$")
_GO_VERSION = re.compile(r"^v\d{1,9}\.\d{1,9}\.\d{1,9}(?:-[0-9A-Za-z.-]{1,80})?(?:\+incompatible)?$")

_REQ_FILE = re.compile(r"^(?:[\w.-]*[-_.])?(?:requirements|constraints)(?:[-_.][\w.-]*)?\.txt$", re.IGNORECASE)
_EXACT_NAMES = {
    "pyproject.toml": "pyproject",
    "poetry.lock": "toml-lock",
    "uv.lock": "toml-lock",
    "pipfile.lock": "pipfile-lock",
    "package-lock.json": "npm-lock",
    "npm-shrinkwrap.json": "npm-lock",
    "cargo.lock": "cargo-lock",
    "go.sum": "go-sum",
    "go.mod": "go-mod",
    # Settings, not dependencies: they only tell which index or registry the packages come from.
    "pip.conf": "index-config",
    "pip.ini": "index-config",
    ".npmrc": "index-config",
}
SUPPORTED_NAMES = ("requirements*.txt", "constraints*.txt", "pyproject.toml", "poetry.lock", "uv.lock", "Pipfile.lock",
                   "package-lock.json", "npm-shrinkwrap.json", "Cargo.lock", "go.sum", "go.mod")


class LockfileError(ValueError):
    """The input cannot be used (unknown file name, too big, unreadable, malformed)."""


@dataclass
class Package:
    ecosystem: str
    name: str
    version: str = ""        # exact version, "" when the manifest only gives a range
    spec: str = ""           # the range for unpinned entries ("" when pinned)
    direct: bool = False
    dev: bool = False
    sources: List[str] = field(default_factory=list)

    @property
    def key(self) -> Tuple[str, str, str]:
        return (self.ecosystem, self.name, self.version)


@dataclass
class Inventory:
    packages: List[Package] = field(default_factory=list)
    files: List[Tuple[str, int]] = field(default_factory=list)   # (file name, entries found)
    skipped: Dict[str, int] = field(default_factory=dict)        # reason -> count
    notes: List[str] = field(default_factory=list)
    truncated: bool = False

    def skip(self, reason: str, n: int = 1) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + n


def file_kind(filename: str) -> Optional[str]:
    base = os.path.basename(filename.replace("\\", "/")).strip()
    if base.lower() in _EXACT_NAMES:
        return _EXACT_NAMES[base.lower()]
    if _REQ_FILE.match(base):
        return "requirements"
    return None


# ---------------------------------------------------------------------------- name/version hygiene
def pep503(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _valid(eco: str, name: str, version: str) -> bool:
    if eco == PYPI:
        return bool(_PYPI_NAME.match(name)) and (not version or bool(_PYPI_VERSION.match(version)))
    if eco == NPM:
        return len(name) <= 214 and bool(_NPM_NAME.match(name)) and (not version or bool(_SEMVER.match(version)))
    if eco == CRATES:
        return bool(_CRATE_NAME.match(name)) and (not version or bool(_SEMVER.match(version)))
    if eco == GO:
        return len(name) <= 300 and bool(_GO_MODULE.match(name)) and (not version or bool(_GO_VERSION.match(version)))
    return False


def _spec_text(spec: str) -> str:
    """A version range as printed: printable ASCII, one line, short."""
    spec = re.sub(r"[^\x20-\x7e]", "", spec).strip()
    return spec[:60]


# ---------------------------------------------------------------------------- line hygiene
MAX_LINE = 2048          # requirements lines
MAX_TOML_LINE = 8192     # TOML lines (lock files carry long inline tables)


_BLANK_RUNS = re.compile(r"\n{2,}")
MAX_LINES = 400_000      # a text dependency file with more lines than this is not a dependency file


def squeeze_blank_lines(text: str) -> str:
    """Runs of empty lines collapsed to one newline, and a file with an absurd number of lines refused: Python
    spends seconds per 10 million lines however cheap each one is, so the cost is bounded here, in C."""
    if text.count("\n") + text.count("\r") > MAX_LINES * 4:
        raise LockfileError(f"more than {MAX_LINES * 4} line breaks; not read")
    text = _BLANK_RUNS.sub("\n", text)
    if text.count("\n") > MAX_LINES:
        raise LockfileError(f"more than {MAX_LINES} lines; not read")
    return text


def _lines(lines: Iterable[str], cap: int, inv: Optional["Inventory"] = None) -> Iterable[str]:
    """*lines* with those longer than *cap* dropped and counted. Every regex in the text parsers runs on a line
    that passed through here, so one huge line cannot drive a pattern into quadratic work."""
    skipped = 0
    for raw in lines:
        if len(raw) > cap:
            skipped += 1
            continue
        yield raw
    if skipped and inv is not None:
        inv.skip(f"line longer than {cap} characters", skipped)
        inv.notes.append(f"{skipped} line(s) longer than {cap} characters were skipped")


# ---------------------------------------------------------------------------- Python
_REQ_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]{0,200}\])?\s*(.*)$")
_PIN = re.compile(r"^===?\s*([^\s,;*]+)$")
_SPECIFIERS = re.compile(r"^(?:(?:~=|===|==|!=|<=|>=|<|>)\s*[0-9A-Za-z.*+!_-]{1,64}\s*(?:,\s*|$))*$")


def parse_requirement(text: str) -> Optional[Tuple[str, str, str]]:
    """PEP 508 string -> (normalised name, exact version or "", range or "") or None."""
    text = text.split(";", 1)[0].strip()        # environment marker
    if not text or "@" in text.split("[", 1)[0] or " @ " in text or "://" in text:
        return None                              # direct references (URLs, paths) have no registry version
    m = _REQ_LINE.match(text)
    if not m:
        return None
    name, rest = m.group(1), m.group(3).strip().strip("()").strip()
    if not _PYPI_NAME.match(name):
        return None
    pin = _PIN.match(rest)
    if pin and _PYPI_VERSION.match(pin.group(1)):
        return pep503(name), pin.group(1), ""
    if rest and not _SPECIFIERS.match(rest):
        return None
    return pep503(name), "", _spec_text(rest)


def _join_continuations(text: str, cap: int) -> Iterable[str]:
    """Lines with backslash continuations joined. A joined line that grows past *cap* is replaced by one over-long
    marker line, so the caller skips it and memory stays bounded."""
    buf: List[str] = []
    size = 0
    for raw in squeeze_blank_lines(text).splitlines():
        if len(raw) > cap:
            buf, size = [], 0
            yield raw[: cap + 1]
            continue
        if raw.endswith("\\"):
            buf.append(raw[:-1])
            size += len(raw)
            if size > cap:
                buf, size = [], 0
                yield "x" * (cap + 1)
            continue
        if buf:
            buf.append(raw)
            raw, buf, size = " ".join(buf), [], 0
        yield raw
    if buf:
        yield " ".join(buf)


def parse_requirements(text: str, inv: Optional[Inventory] = None) -> Iterable[Package]:
    for raw in _lines(_join_continuations(text, MAX_LINE), MAX_LINE, inv):
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line or line.startswith("-"):
            continue                              # -r, -c, -e, --index-url and other options
        line = re.split(r"\s+--?[A-Za-z]", line, maxsplit=1)[0]   # trailing --hash=... options
        req = parse_requirement(line)
        if req:
            yield Package(PYPI, req[0], req[1], req[2], direct=True)


_TOML_STR = re.compile(r'"((?:[^"\\\n]|\\.){0,400})"|\'([^\'\n]{0,400})\'')


def _toml_strings(text: str) -> List[str]:
    return [a if a else b for a, b in _TOML_STR.findall(text)]


def parse_pyproject(text: str, inv: Optional[Inventory] = None) -> Iterable[Package]:
    """Direct dependencies of [project], [project.optional-dependencies], [dependency-groups] and Poetry tables.

    A deliberately small reader for these shapes (Python 3.9 has no tomllib): arrays of PEP 508 strings, and
    Poetry's ``name = "spec"`` / ``name = { version = "spec" }`` lines.
    """
    table = ""
    collecting: Optional[List[str]] = None
    collect_dev = False
    for raw in _lines(squeeze_blank_lines(text).splitlines(), MAX_TOML_LINE, inv):
        line = raw.split(" #", 1)[0].strip() if not raw.lstrip().startswith("#") else ""
        if collecting is not None:
            collecting.append(line)
            if "]" in re.sub(_TOML_STR, "", line):
                for s in _toml_strings(" ".join(collecting)):
                    req = parse_requirement(s)
                    if req:
                        yield Package(PYPI, req[0], req[1], req[2], direct=True, dev=collect_dev)
                collecting = None
            continue
        if not line:
            continue
        if line.startswith("[["):
            table = ""
            continue
        if line.startswith("[") and line.endswith("]") and not set("[]") & set(line[1:-1]):
            table = line[1:-1].strip().replace('"', "").replace("'", "")
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key, value = key.strip().strip('"\''), value.strip()
        array_table = (table == "project" and key == "dependencies") or table in (
            "project.optional-dependencies", "dependency-groups")
        if array_table and value.startswith("["):
            collecting = [value]
            collect_dev = table == "dependency-groups"
            if "]" in re.sub(_TOML_STR, "", value):
                collecting = None
                for s in _toml_strings(value):
                    req = parse_requirement(s)
                    if req:
                        yield Package(PYPI, req[0], req[1], req[2], direct=True, dev=collect_dev)
            continue
        poetry = re.match(r"^tool\.poetry\.(?:(dev-)?dependencies|group\.[^.]+\.dependencies)$", table)
        if poetry and key.lower() != "python" and _PYPI_NAME.match(key):
            dev = bool(poetry.group(1)) or ".group." in table
            spec = ""
            if value.startswith("{"):
                vm = re.search(r"\bversion\s*=\s*[\"']([^\"']{0,80})[\"']", value)
                if not vm:
                    continue                     # git / path / url dependency
                spec = vm.group(1)
            else:
                strs = _toml_strings(value)
                if not strs:
                    continue
                spec = strs[0]
            spec = spec.strip()
            pin = _PIN.match(spec)
            if pin and _PYPI_VERSION.match(pin.group(1)):
                yield Package(PYPI, pep503(key), pin.group(1), "", direct=True, dev=dev)
            else:
                yield Package(PYPI, pep503(key), "", _spec_text(spec), direct=True, dev=dev)


def _toml_package_blocks(text: str, inv: Optional[Inventory] = None) -> Iterable[Dict[str, str]]:
    """``[[package]]`` blocks of poetry.lock / uv.lock / Cargo.lock: top-level string keys (``dependencies`` as
    newline-joined strings), plus ``source_type`` from a ``[package.source]`` table."""
    block: Optional[Dict[str, str]] = None
    sub = ""
    depth = 0                                     # open brackets of a multi-line array
    array_key = ""
    array_parts: List[str] = []
    for raw in _lines(squeeze_blank_lines(text).splitlines(), MAX_TOML_LINE, inv):
        line = raw.strip()
        bare = _TOML_STR.sub("", line)
        if depth:
            depth += bare.count("[") - bare.count("]")
            if array_key:
                array_parts.extend(_toml_strings(line))
            if depth <= 0:
                depth = 0
                if array_key and block is not None:
                    block[array_key] = "\n".join(array_parts)
                array_key = ""
            continue
        if line == "[[package]]":
            if block is not None:
                yield block
            block, sub = {}, ""
            continue
        if block is None:
            continue
        if line.startswith("["):
            header = line.strip("[]").strip()
            if header.startswith("package."):
                sub = header.split(".", 1)[1]
                continue
            yield block                           # [metadata] or any other table ends the packages
            block = None
            continue
        m = re.match(r"^([A-Za-z0-9_-]+)\s*=\s*(.*)$", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2)
        vbare = _TOML_STR.sub("", value)
        if value.startswith("["):
            opened = vbare.count("[") - vbare.count("]")
            wanted = key == "dependencies" and not sub
            if opened > 0:
                depth, array_key, array_parts = opened, key if wanted else "", _toml_strings(value) if wanted else []
            elif wanted:
                block[key] = "\n".join(_toml_strings(value))
            continue
        if sub == "source" and key == "type":
            block["source_type"] = (_toml_strings(value) or [""])[0]
            continue
        if sub:
            continue
        if value.startswith("{"):
            block[key] = value                    # uv.lock: source = { registry = "..." } / { editable = "." }
        else:
            strs = _toml_strings(value)
            if strs:
                block[key] = strs[0]
    if block is not None:
        yield block


PRIVATE = "from another registry or index (private names are not sent)"


def parse_toml_lock(text: str, inv: Optional[Inventory] = None) -> Iterable[Package]:
    """poetry.lock and uv.lock."""
    for b in _toml_package_blocks(text, inv):
        name, version = b.get("name", ""), b.get("version", "")
        source = b.get("source", "")
        if b.get("source_type") in ("git", "directory", "file", "url") or any(
                k in source for k in ("editable", "virtual", "path =", "directory", "git =", "url =")):
            continue
        if b.get("source_type") in ("legacy", "explicit", "supplemental", "primary") or (
                "registry" in source and "//pypi.org/" not in source):
            if inv is not None:
                inv.skip(PRIVATE)
            continue
        if name and version:
            yield Package(PYPI, pep503(name), version, dev=b.get("category") == "dev")


def parse_pipfile_lock(text: str, inv: Optional[Inventory] = None) -> Iterable[Package]:
    data = _json(text)
    if not isinstance(data, dict):
        raise LockfileError("Pipfile.lock is not a JSON object")
    meta_sources = (data.get("_meta") or {}).get("sources") if isinstance(data.get("_meta"), dict) else None
    private_indexes = {s.get("name") for s in meta_sources or [] if isinstance(s, dict)
                       and isinstance(s.get("url"), str) and "//pypi.org/" not in s["url"]}
    for section, dev in (("default", False), ("develop", True)):
        entries = data.get(section)
        if not isinstance(entries, dict):
            continue
        for name, meta in entries.items():
            if not isinstance(meta, dict) or not isinstance(meta.get("version"), str):
                continue
            if meta.get("index") in private_indexes:
                if inv is not None:
                    inv.skip(PRIVATE)
                continue
            pin = _PIN.match(meta["version"].strip())
            if pin and isinstance(name, str):
                yield Package(PYPI, pep503(name), pin.group(1), dev=dev)   # the lock lists transitive ones too


# ---------------------------------------------------------------------------- npm
def _json(text: str):
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise LockfileError(f"not valid JSON ({type(exc).__name__})") from None


_NPM_REGISTRIES = ("https://registry.npmjs.org/", "https://registry.yarnpkg.com/")


def parse_npm_lock(text: str, inv: Optional[Inventory] = None) -> Iterable[Package]:
    data = _json(text)
    if not isinstance(data, dict):
        raise LockfileError("package-lock.json is not a JSON object")
    packages = data.get("packages")
    direct: set = set()
    if isinstance(packages, dict):
        root = packages.get("")
        if isinstance(root, dict):
            for k in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
                if isinstance(root.get(k), dict):
                    direct.update(n for n in root[k] if isinstance(n, str))
        for path, meta in packages.items():
            if not isinstance(path, str) or not isinstance(meta, dict) or "node_modules/" not in path:
                continue
            if meta.get("link") or not isinstance(meta.get("version"), str):
                continue
            resolved = meta.get("resolved")
            if isinstance(resolved, str) and not resolved.startswith(("https://", "http://")):
                continue                          # file:, git+ssh:, workspace links
            if isinstance(resolved, str) and not resolved.startswith(_NPM_REGISTRIES):
                if inv is not None:
                    inv.skip(PRIVATE)
                continue
            name = meta.get("name") if isinstance(meta.get("name"), str) else path.rsplit("node_modules/", 1)[1]
            top = path.count("node_modules/") == 1 and path.startswith("node_modules/")
            yield Package(NPM, name, meta["version"], direct=top and name in direct, dev=bool(meta.get("dev")))
        return
    deps = data.get("dependencies")                # lockfileVersion 1
    stack: List[Tuple[Dict, int]] = [(deps, 0)] if isinstance(deps, dict) else []
    while stack:
        level, depth = stack.pop()
        if depth > 64:
            continue
        for name, meta in level.items():
            if not isinstance(name, str) or not isinstance(meta, dict):
                continue
            resolved = meta.get("resolved")
            if isinstance(resolved, str) and not resolved.startswith(_NPM_REGISTRIES):
                if inv is not None and resolved.startswith(("https://", "http://")):
                    inv.skip(PRIVATE)
            elif isinstance(meta.get("version"), str):
                # lockfileVersion 1 hoists everything to the top level: direct dependencies are unknown
                yield Package(NPM, name, meta["version"], dev=bool(meta.get("dev")))
            if isinstance(meta.get("dependencies"), dict):
                stack.append((meta["dependencies"], depth + 1))


# ---------------------------------------------------------------------------- Rust
_CRATES_SOURCES = ("registry+https://github.com/rust-lang/crates.io-index", "sparse+https://index.crates.io/")


def parse_cargo_lock(text: str, inv: Optional[Inventory] = None) -> Iterable[Package]:
    blocks = list(_toml_package_blocks(text, inv))
    direct: set = set()
    for b in blocks:
        if not b.get("source"):                   # workspace members: their dependencies are direct
            direct.update(d.split(" ", 1)[0] for d in b.get("dependencies", "").split("\n") if d)
    for b in blocks:
        source = b.get("source", "")
        if not source:
            continue
        if source not in _CRATES_SOURCES:
            if inv is not None:
                inv.skip(PRIVATE if source.startswith(("registry+", "sparse+")) else "git or path dependency")
            continue
        name, version = b.get("name", ""), b.get("version", "")
        if name and version:
            yield Package(CRATES, name, version, direct=name in direct)


# ---------------------------------------------------------------------------- Go
def go_version_key(v: str) -> Tuple:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?", v)
    if not m:
        return (0, 0, 0, 0, ())
    pre = m.group(4)
    pre_key: Tuple = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".")) if pre else ()
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, pre_key)


def parse_go_sum(text: str) -> Iterable[Package]:
    """go.sum lists every module version the build graph mentions. Per module, the highest version with a full
    module hash (a line without ``/go.mod``: what was actually downloaded) is taken as the one in use."""
    full: Dict[str, List[str]] = {}
    modonly: Dict[str, List[str]] = {}
    for raw in _lines(squeeze_blank_lines(text).splitlines(), MAX_LINE, None):
        parts = raw.split()
        if len(parts) != 3 or not parts[2].startswith("h1:"):
            continue
        module, version = parts[0], parts[1]
        target = full
        if version.endswith("/go.mod"):
            version, target = version[: -len("/go.mod")], modonly
        target.setdefault(module, []).append(version)
    for module in sorted(set(full) | set(modonly)):
        versions = full.get(module) or modonly.get(module) or []
        yield Package(GO, module, max(versions, key=go_version_key))


def parse_go_mod(text: str) -> Iterable[Package]:
    """``require`` lines of go.mod (exact versions MVS selected; ``// indirect`` marks transitive ones)."""
    in_block = False
    for raw in _lines(squeeze_blank_lines(text).splitlines(), MAX_LINE, None):
        line = raw.strip()
        if in_block:
            if line.startswith(")"):
                in_block = False
                continue
            body = line
        elif line.startswith("require ("):
            in_block = True
            continue
        elif line.startswith("require "):
            body = line[len("require "):]
        else:
            continue
        indirect = "// indirect" in body
        parts = body.split("//", 1)[0].split()
        if len(parts) == 2:
            yield Package(GO, parts[0], parts[1], direct=not indirect)


# ---------------------------------------------------------------------------- private indexes
_PUBLIC_PYPI_HOSTS = ("pypi.org", "pypi.python.org", "files.pythonhosted.org")
_PUBLIC_NPM_HOSTS = ("registry.npmjs.org", "registry.yarnpkg.com")
_INDEX_OPTION_LINE = re.compile(
    r"^[ \t]*(?:-[if][ \t]*|(?:--index-url|--extra-index-url|--find-links|index[-_]url|extra[-_]index[-_]url|find[-_]links)"
    r"(?:[ \t]*[=:][ \t]*|[ \t]+))(\S{1,2000})",
    re.IGNORECASE | re.MULTILINE)
_NPMRC_REGISTRY = re.compile(r"^\s*(?:(@[A-Za-z0-9._~-]+):)?registry\s*=\s*(\S+)", re.IGNORECASE)
# [tool.uv] / [[tool.uv.index]] / [[tool.poetry.source]] ... and the lines up to the next table header.
_TOML_INDEX_TABLE = re.compile(
    r"^[ \t]*\[\[?[ \t]*(tool\.(?:uv(?:\.index|\.pip)?|poetry\.source|pdm\.source))[ \t]*\]\]?[ \t]*\r?\n"
    r"((?:[ \t]*[^\[\s][^\n]*\n|[ \t]*\n)*)", re.MULTILINE)
# Also inside inline tables: index = [{ url = "https://x.corp/simple" }]
_TOML_INDEX_URL = re.compile(r"(?<![\w-])(?:url|index[-_]url|extra[-_]index[-_]url|find[-_]links)[ \t]*=[ \t]*(\S[^\n]*)$",
                             re.IGNORECASE | re.MULTILINE)


def _host_of(url: str) -> str:
    m = re.match(r"^\s*[\"']?(?:[A-Za-z][A-Za-z0-9+.-]*:)?//(?:[^/@\s]*@)?([^/:?#\s\"']*)", url)
    return m.group(1).lower() if m else ""


def _public(url: str, hosts: Tuple[str, ...]) -> bool:
    return _host_of(url) in hosts            # anything else, an unparsable value or ${VARIABLE} included, is private


def private_pypi_index(kind: str, text: str) -> bool:
    """True when a requirements file, pip.conf or pyproject.toml declares an index other than PyPI. Fail closed:
    packages of a project with a custom index may be internal names, so none of them is sent anywhere."""
    low = text.lower()
    # --find-links / -f to wheels outside PyPI (a folder or a company host) counts too (review 19)
    if kind in ("requirements", "index-config") and ("index" in low or "-i" in low or "find" in low or "-f" in low):
        # One pass in C over the whole text: a file of millions of blank lines costs next to nothing.
        for m in _INDEX_OPTION_LINE.finditer(text):
            if not _public(m.group(1), _PUBLIC_PYPI_HOSTS):
                return True
    elif kind == "pyproject" and ("index" in low or "source" in low or "find" in low):
        for table in _TOML_INDEX_TABLE.finditer(text + chr(10)):
            for m in _TOML_INDEX_URL.finditer(table.group(2)):
                if not _public(m.group(1), _PUBLIC_PYPI_HOSTS):
                    return True
    return False


def private_npm_registries(text: str) -> Tuple[bool, List[str]]:
    """(every package is private, private ``@scope`` prefixes) from an .npmrc."""
    everything, scopes = False, []
    for line in (text.splitlines()[:MAX_LINES] if "registry" in text.lower() else ()):
        m = _NPMRC_REGISTRY.match(line[:MAX_LINE])
        if m and not _public(m.group(2), _PUBLIC_NPM_HOSTS):
            if m.group(1):
                scopes.append(m.group(1).lower() + "/")
            else:
                everything = True
    return everything, scopes


# ---------------------------------------------------------------------------- entry points
def _parse_one(kind: str, text: str, inv: Inventory) -> List[Package]:
    if kind == "index-config":
        return []
    if kind == "requirements":
        return list(parse_requirements(text, inv))
    if kind == "pyproject":
        return list(parse_pyproject(text, inv))
    if kind == "toml-lock":
        return list(parse_toml_lock(text, inv))
    if kind == "pipfile-lock":
        return list(parse_pipfile_lock(text, inv))
    if kind == "npm-lock":
        return list(parse_npm_lock(text, inv))
    if kind == "cargo-lock":
        return list(parse_cargo_lock(text, inv))
    if kind == "go-sum":
        return list(parse_go_sum(text))
    if kind == "go-mod":
        return list(parse_go_mod(text))
    raise LockfileError(f"unsupported file kind {kind}")


def build_inventory(files: List[Tuple[str, str]]) -> Inventory:
    """*files*: (display name, text). Merges entries: exact versions from lockfiles win, ``direct`` and ``dev``
    flags from manifests are carried over, invalid names/versions are dropped and counted."""
    inv = Inventory()
    merged: Dict[Tuple[str, str, str], Package] = {}
    direct_names: Dict[Tuple[str, str], bool] = {}
    unpinned: Dict[Tuple[str, str], Package] = {}
    go_mod_versions: Dict[str, str] = {}
    parsed: List[Tuple[str, str, List[Package]]] = []
    private_pypi = False
    npm_all, npm_scopes = False, []
    for name, text in files:
        kind = file_kind(name) or ""
        if private_pypi_index(kind, text):
            private_pypi = True
            inv.notes.append(f"{os.path.basename(name)} declares a package index other than PyPI: Python packages "
                             "are treated as private and not sent anywhere")
        if kind == "index-config" and os.path.basename(name).lower() == ".npmrc":
            everything, scopes = private_npm_registries(text)
            npm_all = npm_all or everything
            npm_scopes += scopes
            if everything or scopes:
                inv.notes.append(f"{os.path.basename(name)} declares a registry other than npmjs.org: "
                                 f"{'npm packages are' if everything else 'scoped npm packages are'} treated as private "
                                 "and not sent anywhere")
        try:
            pkgs = _parse_one(kind, text, inv)
        except LockfileError as exc:
            inv.notes.append(f"{os.path.basename(name)}: {exc}")
            inv.files.append((os.path.basename(name), 0))
            continue
        parsed.append((name, kind, pkgs))
        if kind == "go-mod":
            go_mod_versions.update({p.name: p.version for p in pkgs if p.version})
    for name, kind, pkgs in parsed:
        label = os.path.basename(name)
        count = 0
        for p in pkgs:
            if kind == "go-sum" and p.name in go_mod_versions:
                continue                          # go.mod names the selected version exactly
            if not _valid(p.ecosystem, p.name, p.version):
                inv.skip("invalid name or version")
                continue
            if (p.ecosystem == PYPI and private_pypi) or (
                    p.ecosystem == NPM and (npm_all or p.name.lower().startswith(tuple(npm_scopes)))):
                inv.skip(PRIVATE)
                continue
            count += 1
            if p.direct and not p.version:   # manifests (pyproject) name direct dependencies without a version
                direct_names[(p.ecosystem, p.name)] = direct_names.get((p.ecosystem, p.name), False) or not p.dev
            if not p.version:
                unpinned.setdefault((p.ecosystem, p.name), p)
                if label not in unpinned[(p.ecosystem, p.name)].sources:
                    unpinned[(p.ecosystem, p.name)].sources.append(label)
                continue
            have = merged.get(p.key)
            if have is None:
                if len(merged) >= MAX_PACKAGES:
                    inv.truncated = True
                    continue
                have = merged[p.key] = Package(p.ecosystem, p.name, p.version, direct=p.direct, dev=p.dev)
            else:
                have.direct = have.direct or p.direct
                have.dev = have.dev and p.dev
            if label not in have.sources:
                have.sources.append(label)
        inv.files.append((label, count))
    pinned_names = {(p.ecosystem, p.name) for p in merged.values()}
    for p in merged.values():
        if (p.ecosystem, p.name) in direct_names:
            p.direct = True
            p.dev = p.dev and not direct_names[(p.ecosystem, p.name)]
    for key, p in unpinned.items():
        if key not in pinned_names and len(merged) + len(inv.packages) < MAX_PACKAGES:
            inv.packages.append(p)
    inv.packages = sorted(merged.values(), key=lambda p: (not p.direct, p.ecosystem, p.name)) + \
        sorted(inv.packages, key=lambda p: (p.ecosystem, p.name))
    if inv.truncated:
        inv.notes.append(f"more than {MAX_PACKAGES} packages: the rest were not checked")
    return inv


def read_project(path: str) -> List[Tuple[str, str]]:
    """Files to parse for *path*: a supported file, or a directory (its supported files at the top level and in a
    ``requirements/`` subdirectory; not recursive). Sizes are bounded; symlinks must resolve to a supported name."""
    if not isinstance(path, str) or not path.strip():
        raise LockfileError("path is empty")
    p = os.path.expanduser(path.strip())
    if not os.path.isabs(p):
        raise LockfileError("path must be absolute (the server does not run in your project directory)")
    if os.path.isdir(p):
        candidates = []
        for base in (p, os.path.join(p, "requirements")):
            try:
                names = sorted(os.listdir(base)) if os.path.isdir(base) else []
            except OSError as exc:
                raise LockfileError(f"cannot list the directory: {exc.strerror or exc}") from None
            candidates += [os.path.join(base, n) for n in names if file_kind(n)]
        if not any(file_kind(c) != "index-config" for c in candidates):
            candidates = []
        if not candidates:
            raise LockfileError("no supported dependency file in this directory (looked for: "
                                + ", ".join(SUPPORTED_NAMES) + ")")
    elif os.path.isfile(p):
        if not file_kind(p):
            raise LockfileError("unsupported file name; supported: " + ", ".join(SUPPORTED_NAMES))
        candidates = [p]
    else:
        raise LockfileError("path does not exist")
    out: List[Tuple[str, str]] = []
    total = 0
    for c in candidates[:MAX_FILES]:
        real = os.path.realpath(c)
        if file_kind(real) != file_kind(c) or not os.path.isfile(real):
            continue                              # a symlink to something that is not this kind of file
        try:
            size = os.path.getsize(real)
            if size > MAX_FILE_BYTES:
                raise LockfileError(f"{os.path.basename(c)} is larger than {MAX_FILE_BYTES // 1_000_000} MB")
            total += size
            if total > MAX_TOTAL_BYTES:
                raise LockfileError("dependency files are larger than "
                                    f"{MAX_TOTAL_BYTES // 1_000_000} MB together; pass one file")
            with open(real, "rb") as fh:
                data = fh.read(MAX_FILE_BYTES + 1)
        except OSError as exc:
            raise LockfileError(f"cannot read {os.path.basename(c)}: {exc.strerror or exc}") from None
        rel = os.path.relpath(c, p) if os.path.isdir(p) else os.path.basename(c)
        out.append((rel.replace("\\", "/"), data.decode("utf-8-sig", errors="replace")))
    if not out:
        raise LockfileError("no readable supported dependency file")
    return out


__all__ = ["ECOSYSTEMS", "GO", "NPM", "PYPI", "CRATES", "Inventory", "LockfileError", "Package", "SUPPORTED_NAMES",
           "build_inventory", "file_kind", "go_version_key", "parse_requirement", "read_project"]
