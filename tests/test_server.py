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
    return Server(runtime_factory=lambda: rt, out=out), rt, out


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


if __name__ == "__main__":
    unittest.main()
