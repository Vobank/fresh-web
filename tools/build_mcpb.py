"""Build the MCPB bundle (``dist/<name>-mcp.mcpb``): the MCP server packed for Claude Desktop and other MCPB hosts.

    python -I tools/build_mcpb.py [--out dist]

An MCPB file is a zip with ``manifest.json`` at its root (https://github.com/modelcontextprotocol/mcpb, manifest
0.3). This one holds the server package, ``LICENSE`` and a tiny ``mcpb_entry.py`` that puts the bundle folder on
``sys.path`` and runs ``python -m <package>``: the server is pure standard library, so nothing is installed. The host
runs it with the user's own Python 3.9+ (the ``py`` launcher on Windows, ``python3`` elsewhere).
Reproducible: entries are sorted and dated 1980-01-01 and text files get LF line endings (a Windows checkout with
CRLF builds the same bytes as Linux CI), and nothing that changes between releases without the code changing (the
README) is inside. So the same package sources give the same SHA-256, which ``server.json`` pins for the MCP
Registry; ``--check`` fails when they differ. Prints the file's path and SHA-256.
"""
import argparse
import hashlib
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# What differs between the Vobank servers; chosen by the plugin's name.
SERVERS = {
    "fresh-web": {"package": "fresh_web", "platforms": ["darwin", "win32", "linux"], "title": "Fresh Web",
                  "description": "Keyless, current web access: search (web, news, tech), clean page and PDF reading, "
                                 "research with dated citations, claim checks and dependency vulnerability checks. "
                                 "Python standard library only, no API keys, no telemetry."},
    "arms": {"package": "claude_arms", "platforms": ["win32"], "title": "Arms",
             "description": "Hands and eyes on Windows inside Windows Sandbox or a VM: screenshots, mouse, keyboard, "
                            "windows and UI elements, with a fail-safe corner, rate limits and an audit log. The real "
                            "desktop only with your explicit consent. Python standard library only."},
}

ENTRY = '''"""Entry of the MCPB bundle (Claude Desktop and other MCPB hosts): runs the {pkg} MCP server from this folder.

Started as ``python -I mcpb_entry.py``: -I keeps the user's environment and current folder out of sys.path, so only
this bundle's own package is imported.
"""
import os
import runpy
import sys

if sys.version_info < (3, 9):
    sys.exit("{name} needs Python 3.9 or newer: https://www.python.org/downloads/")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.argv[0] = "{pkg}"
runpy.run_module("{pkg}", run_name="__main__", alter_sys=True)
'''


def manifest(plugin: dict, conf: dict) -> dict:
    name = plugin["name"]
    args = ["-I", "${__dirname}/mcpb_entry.py"]
    return {
        "manifest_version": "0.3",
        "name": name,
        "display_name": conf["title"],
        "version": plugin["version"],
        "description": conf["description"],
        "author": {"name": plugin["author"]["name"], "url": plugin["author"].get("url") or plugin["repository"]},
        "repository": {"type": "git", "url": plugin["repository"]},
        "homepage": plugin.get("homepage", plugin["repository"]),
        "license": plugin.get("license", "MIT"),
        "keywords": plugin.get("keywords", []),
        "server": {
            "type": "python",
            "entry_point": "mcpb_entry.py",
            "mcp_config": {
                "command": "python3",
                "args": args,
                "platform_overrides": {"win32": {"command": "py", "args": ["-3"] + args}},
            },
        },
        "compatibility": {"platforms": conf["platforms"], "runtimes": {"python": ">=3.9"}},
    }


def files(package: str):
    """(path on disk, path in the zip) for the package's sources and the docs, sorted."""
    out = []
    pkg_dir = os.path.join(ROOT, package)
    for dp, dns, fns in os.walk(pkg_dir):
        dns[:] = sorted(d for d in dns if d != "__pycache__")
        for fn in sorted(fns):
            if fn.endswith((".pyc", ".pyo")):
                continue
            full = os.path.join(dp, fn)
            out.append((full, os.path.relpath(full, ROOT).replace(os.sep, "/")))
    out.append((os.path.join(ROOT, "LICENSE"), "LICENSE"))
    return sorted(out, key=lambda x: x[1])


TEXT = (".py", ".md", ".txt", ".json", ".html", ".css", ".js", "LICENSE")


def normalised(arc: str, data: bytes) -> bytes:
    """LF line endings for text files, whatever the checkout did (core.autocrlf on Windows)."""
    return data.replace(b"\r\n", b"\n") if arc.endswith(TEXT) else data


def build(out_dir: str) -> str:
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        plugin = json.load(f)
    conf = SERVERS[plugin["name"]]
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{plugin['name']}-mcp.mcpb")   # the registry wants "mcp" in the file name

    def add(z, arc, data: bytes):
        info = zipfile.ZipInfo(arc, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        z.writestr(info, data)

    with zipfile.ZipFile(path, "w") as z:
        add(z, "manifest.json", (json.dumps(manifest(plugin, conf), indent=2) + "\n").encode("utf-8"))
        add(z, "mcpb_entry.py", ENTRY.format(pkg=conf["package"], name=plugin["name"]).encode("utf-8"))
        for full, arc in files(conf["package"]):
            with open(full, "rb") as f:
                add(z, arc, normalised(arc, f.read()))
    return path


def pinned() -> dict:
    """The MCPB package entry of server.json (the MCP Registry listing)."""
    with open(os.path.join(ROOT, "server.json"), encoding="utf-8") as f:
        server = json.load(f)
    return next(p for p in server["packages"] if p["registryType"] == "mcpb")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"), help="folder for the .mcpb file (default: dist)")
    ap.add_argument("--check", action="store_true",
                    help="fail unless server.json pins this bundle (file name, version and SHA-256)")
    a = ap.parse_args()
    path = build(a.out)
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    print(path)
    print("sha256", digest)
    if a.check:
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            version = json.load(f)["version"]
        pkg = pinned()
        want = (os.path.basename(path), version, digest)
        got = (pkg["identifier"].rsplit("/", 1)[-1], pkg.get("version"), pkg.get("fileSha256"))
        if got != want or f"/releases/download/v{version}/" not in pkg["identifier"]:
            print(f"server.json pins {got} at {pkg['identifier']}; this build is {want}: update server.json",
                  file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
