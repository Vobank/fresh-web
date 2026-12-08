"""The command line (python -m fresh_web ...) offline subcommands run end to end."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fresh_web import __main__ as cli
from fresh_web.cache import DiskCache


class ClearCache(unittest.TestCase):
    def test_clear_cache_runs_and_empties_the_cache_dir(self):
        # v0.1.0 crashed here with UnboundLocalError: a local `import os` in another branch of main()
        # made `os` local to the whole function.
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            DiskCache(cache).set("search", "q", {"x": 1})
            self.assertEqual(DiskCache(cache).get("search", "q", ttl=3600), {"x": 1})
            out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")  # _print writes to .buffer
            with mock.patch.dict(os.environ, {"FRESH_WEB_CACHE_DIR": str(cache)}), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                try:
                    code = cli.main(["clear-cache"])
                except SystemExit as e:  # argparse-style exit
                    code = e.code
            self.assertIn(code, (0, None))
            self.assertIsNone(DiskCache(cache).get("search", "q", ttl=3600))
            out.seek(0)
            self.assertIn("removed 1 cache file", out.read())


if __name__ == "__main__":
    unittest.main()
