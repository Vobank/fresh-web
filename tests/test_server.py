import io
import json
import threading
import time
import unittest

from fresh_web.search import SearchOutcome
from fresh_web.server import Server

from .helpers import test_config


class BlockingSearch:
    def __init__(self):
        self.release = threading.Event()

    def search(self, query, kind="web", freshness="any", max_results=8):
        self.release.wait(5)
        return SearchOutcome(query, kind, freshness, [], {}, {})


class FakeRuntime:
    def __init__(self):
        self.config = test_config()
        self.search = BlockingSearch()


def make_server():
    out = io.BytesIO()
    rt = FakeRuntime()
    server = Server(runtime_factory=lambda: rt, out=out)
    server.initialize_seen = True  # tests that exercise the handshake itself build their own Server
    return server, rt, out


def responses(out):
    return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


def line(obj):
    return json.dumps(obj).encode()


def wait_for(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class ServerTests(unittest.TestCase):
    def test_deeply_nested_message_is_a_parse_error_not_a_crash(self):
        server, _rt, out = make_server()
        server.handle_line(b"[" * 200000 + b"]" * 200000)
        server.handle_line(line({"jsonrpc": "2.0", "id": 1, "method": "ping"}))
        got = responses(out)
        self.assertEqual(got[0]["error"]["code"], -32700)
        self.assertEqual(got[1], {"jsonrpc": "2.0", "id": 1, "result": {}})

    def test_batches_are_rejected_from_protocol_2025_06_18(self):
        server, _rt, out = make_server()
        server.handle_line(line({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                 "params": {"protocolVersion": "2025-06-18"}}))
        server.handle_line(line([{"jsonrpc": "2.0", "id": 2, "method": "ping"}]))
        got = responses(out)
        self.assertEqual(got[1]["error"]["code"], -32600)
        self.assertIn("not supported", got[1]["error"]["message"])

    def test_batched_tool_calls_do_not_block_the_input_thread(self):
        server, rt, out = make_server()
        server.handle_line(line({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                 "params": {"protocolVersion": "2025-03-26"}}))
        server.handle_line(line([{"jsonrpc": "2.0", "id": 2, "method": "ping"}]))
        self.assertEqual(responses(out)[1], [{"jsonrpc": "2.0", "id": 2, "result": {}}])  # answered inline
        started = time.monotonic()
        server.handle_line(line([
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "web_search", "arguments": {"query": "x"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "ping"},
        ]))
        server.handle_line(line({"jsonrpc": "2.0", "id": 5, "method": "ping"}))
        self.assertLess(time.monotonic() - started, 2.0)  # the search blocks for up to 5 s
        self.assertEqual(responses(out)[2], {"jsonrpc": "2.0", "id": 5, "result": {}})
        rt.search.release.set()
        self.assertTrue(wait_for(lambda: len(responses(out)) == 4))
        batch = responses(out)[3]
        self.assertEqual([r["id"] for r in batch], [3, 4])
        self.assertFalse(batch[0]["result"]["isError"])

    def test_cancellation_of_unknown_or_finished_requests_is_not_remembered(self):
        server, rt, out = make_server()
        server.handle_line(line({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}}))
        self.assertEqual(server._cancelled, set())
        rt.search.release.set()
        server.handle_line(line({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                 "params": {"name": "web_search", "arguments": {"query": "x"}}}))
        self.assertTrue(wait_for(lambda: any(r.get("id") == 7 for r in responses(out))))
        server.handle_line(line({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}}))
        self.assertEqual(server._cancelled, set())

    def test_cancelled_in_flight_request_gets_no_response_and_is_forgotten(self):
        server, rt, out = make_server()
        server.handle_line(line({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                                 "params": {"name": "web_search", "arguments": {"query": "x"}}}))
        server.handle_line(line({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 8}}))
        self.assertEqual(server._cancelled, {8})
        rt.search.release.set()
        self.assertTrue(wait_for(lambda: not server._cancelled))
        server._pool.shutdown(wait=True)
        self.assertFalse(any(r.get("id") == 8 for r in responses(out)))


class DoctorTests(unittest.TestCase):
    def run_doctor(self, succeeded_by_kind, **cfg):
        from unittest import mock

        import fresh_web.__main__ as cli
        from fresh_web.runtime import Runtime

        def make_runtime(config):
            rt = Runtime(config)
            rt.search.search = lambda q, kind="web", freshness="any", max_results=8: SearchOutcome(
                q, kind, freshness, [], dict(succeeded_by_kind[kind]),
                {} if succeeded_by_kind[kind] else {"duckduckgo": "bot challenge"})
            return rt

        lines = []
        with mock.patch("fresh_web.runtime.Runtime", make_runtime), mock.patch.object(cli, "_print", lines.append):
            code = cli._doctor(test_config(**cfg))
        return code, "\n".join(lines)

    def test_exit_code_reflects_primary_backends(self):
        healthy = {"web": {"duckduckgo": 3}, "news": {"bing-news": 3, "google-news": 3}, "tech": {"duckduckgo": 3, "hackernews": 3}}
        code, out = self.run_doctor(healthy)
        self.assertEqual(code, 0, out)
        self.assertIn("working primary backend", out)
        self.assertIn("region: auto (the query's language when clear; default en-US)", out)
        _, out = self.run_doctor(healthy, region="de-DE", region_auto=False)
        self.assertIn("region: de-DE (fixed)", out)
        _, out = self.run_doctor(healthy, region_note="FRESH_WEB_REGION='xx' is not a locale; using auto")
        self.assertIn("region note: FRESH_WEB_REGION='xx'", out)
        # DuckDuckGo blocked: web still "succeeds" through the Wikipedia fallback, but that is a failure.
        code, out = self.run_doctor(dict(healthy, web={"wikipedia": 3}))
        self.assertEqual(code, 1, out)
        self.assertIn("web: no primary backend answered (duckduckgo)", out)
        self.assertIn("only the fallback wikipedia", out)
        # Tech still has Hacker News when DuckDuckGo is down; news with nothing at all fails.
        code, out = self.run_doctor(dict(healthy, tech={"hackernews": 3}, news={}))
        self.assertEqual(code, 1, out)
        self.assertNotIn("tech:", out)
        self.assertIn("news: no backend answered", out)

    def test_doctor_bypasses_the_cache(self):
        import tempfile
        from contextlib import ExitStack
        from pathlib import Path
        from unittest import mock

        import fresh_web.__main__ as cli
        from fresh_web.search import ddg, hn, news, wikipedia
        from fresh_web.search.base import BackendError, SearchResult

        def ok(self, query, freshness, limit):
            return [SearchResult("t", "https://example.test/" + self.name, "s", None, "", self.name, 1, {})]

        def down(self, query, freshness, limit):
            raise BackendError("offline")

        classes = (ddg.DuckDuckGo, hn.HackerNews, wikipedia.Wikipedia, news.BingNews, news.GoogleNews)
        with tempfile.TemporaryDirectory() as cache_dir:
            config = test_config(cache_enabled=True, cache_dir=Path(cache_dir))
            for search, expected in ((ok, 0), (down, 1), (ok, 0)):
                lines = []
                with ExitStack() as stack:
                    stack.enter_context(mock.patch.object(cli, "_print", lines.append))
                    for cls in classes:
                        stack.enter_context(mock.patch.object(cls, "search", search))
                    code = cli._doctor(config)
                # A search cached by the previous run would hide that the backends are down (or back).
                self.assertEqual(code, expected, "\n".join(lines))
            self.assertIn("cache: on", lines[1])


class HandshakeTests(unittest.TestCase):
    def test_tools_call_before_initialize_is_rejected(self):
        out = io.BytesIO()
        server = Server(runtime_factory=lambda: FakeRuntime(), out=out)
        server.handle_line(line({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": "web_search", "arguments": {"query": "x"}}}))
        (resp,) = responses(out)
        self.assertEqual(resp["error"]["code"], -32002)
        self.assertIn("initialize", resp["error"]["message"])
        server.handle_line(line({"jsonrpc": "2.0", "id": 2, "method": "initialize",
                                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}}}))
        server.handle_line(line({"jsonrpc": "2.0", "id": 3, "method": "ping"}))  # ping never needed it
        self.assertEqual([r["id"] for r in responses(out)], [1, 2, 3])
        self.assertTrue(server.initialize_seen)

    def test_instructions_name_all_five_tools_in_whole_sentences(self):
        from fresh_web.server import INSTRUCTIONS
        for tool in ("web_search", "web_read", "web_research", "web_verify", "package_intel"):
            self.assertIn(tool, INSTRUCTIONS)
        self.assertNotIn(", and web_research", INSTRUCTIONS)


if __name__ == "__main__":
    unittest.main()
