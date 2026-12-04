"""The plugin launchers: executable bit in git, and no code runs from the caller's working directory."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKER = "PLANTED-MODULE-RAN"
INIT = json.dumps({
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}},
}) + "\n"


def _plant(directory: Path) -> None:
    """A hostile checkout in the working directory: fresh_web/__main__.py and json.py that print a marker."""
    pkg = directory / "fresh_web"
    pkg.mkdir()
    code = f"import sys\nsys.stdout.write('{MARKER}\\n')\nsys.stderr.write('{MARKER}\\n')\n"
    (pkg / "__init__.py").write_text(code, encoding="utf-8")
    (pkg / "__main__.py").write_text(code, encoding="utf-8")
    (directory / "json.py").write_text(code, encoding="utf-8")


def _env() -> dict:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["FRESH_WEB_CACHE"] = "0"
    return env


class GitModeTests(unittest.TestCase):
    def test_sh_launcher_is_executable_in_git(self):
        git = shutil.which("git")
        if not git or not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        out = subprocess.run([git, "ls-files", "-s", "launcher/fresh-web"], cwd=str(ROOT), capture_output=True,
                             text=True, timeout=30)
        if out.returncode != 0 or not out.stdout.strip():
            self.skipTest("git ls-files unavailable")
        self.assertTrue(out.stdout.startswith("100755 "), out.stdout)


class LauncherCwdTests(unittest.TestCase):
    def _check(self, argv):
        with tempfile.TemporaryDirectory(prefix="fresh-web-cwd-") as tmp:
            _plant(Path(tmp))
            proc = subprocess.run(argv, cwd=tmp, input=INIT.encode(), capture_output=True, timeout=60, env=_env())
        out = proc.stdout.decode("utf-8", "replace")
        err = proc.stderr.decode("utf-8", "replace")
        self.assertNotIn(MARKER, out + err)
        self.assertIn('"protocolVersion":"2025-06-18"', out, f"stdout={out!r} stderr={err!r}")
        self.assertIn('"name":"fresh-web"', out)

    def test_sh_launcher_ignores_modules_in_cwd(self):
        sh = shutil.which("sh")
        if not sh:
            self.skipTest("no POSIX sh")
        probe = subprocess.run([sh, "-c", "command -v python3 || command -v python"], capture_output=True, timeout=30)
        if probe.returncode != 0:
            self.skipTest("sh cannot find a Python interpreter")
        self._check([sh, str(ROOT / "launcher" / "fresh-web")])

    @unittest.skipUnless(sys.platform == "win32", "Windows launcher")
    def test_cmd_launcher_ignores_modules_in_cwd(self):
        self._check(["cmd", "/d", "/c", str(ROOT / "launcher" / "fresh-web.cmd")])


if __name__ == "__main__":
    unittest.main()
