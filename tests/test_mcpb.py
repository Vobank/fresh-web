"""tools/build_mcpb.py: the MCPB bundle for Claude Desktop and the MCP Registry."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_mcpb  # noqa: E402


class McpbBundle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = build_mcpb.build(cls.tmp.name)
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            cls.plugin = json.load(f)
        with zipfile.ZipFile(cls.path) as z:
            cls.names = z.namelist()
            cls.manifest = json.loads(z.read("manifest.json"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_name_and_manifest(self):
        self.assertTrue(os.path.basename(self.path).endswith("-mcp.mcpb"))   # the registry wants "mcp" in it
        m = self.manifest
        for key in ("manifest_version", "name", "version", "description", "author", "server"):
            self.assertIn(key, m)
        self.assertEqual(m["manifest_version"], "0.3")
        self.assertEqual((m["name"], m["version"]), (self.plugin["name"], self.plugin["version"]))
        server = m["server"]
        self.assertEqual(server["type"], "python")
        self.assertEqual(server["mcp_config"]["args"], ["-I", "${__dirname}/mcpb_entry.py"])
        self.assertEqual(server["mcp_config"]["platform_overrides"]["win32"]["command"], "py")
        self.assertIn(server["entry_point"], self.names)

    def test_holds_the_package_and_nothing_compiled(self):
        pkg = build_mcpb.SERVERS[self.plugin["name"]]["package"]
        self.assertIn(pkg + "/__main__.py", self.names)
        self.assertIn("LICENSE", self.names)
        self.assertFalse([n for n in self.names if n.endswith(".pyc") or "__pycache__" in n])
        self.assertFalse([n for n in self.names if n.startswith(("tests/", ".git", "dist/"))])

    def test_same_sources_same_bytes(self):
        with tempfile.TemporaryDirectory() as other:
            again = build_mcpb.build(other)
            digest = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()   # noqa: E731
            self.assertEqual(digest(again), digest(self.path))

    def test_the_bundle_starts_and_lists_its_tools(self):
        with tempfile.TemporaryDirectory() as out:
            with zipfile.ZipFile(self.path) as z:
                z.extractall(out)
            msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "test", "version": "1"}}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
            stdin = "".join(json.dumps(m) + "\n" for m in msgs)
            p = subprocess.run([sys.executable, "-I", os.path.join(out, "mcpb_entry.py")], input=stdin,
                               capture_output=True, text=True, timeout=60, cwd=out)
            replies = {r.get("id"): r for r in map(json.loads, p.stdout.splitlines()) if r.get("id")}
            self.assertIn("serverInfo", replies[1]["result"], p.stderr[-500:])
            self.assertTrue(replies[2]["result"]["tools"], p.stderr[-500:])


if __name__ == "__main__":
    unittest.main()
