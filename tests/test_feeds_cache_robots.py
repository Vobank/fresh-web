import json
import os
import time
import unittest
from pathlib import Path

from fresh_web.cache import DiskCache
from fresh_web.feeds import is_feed, parse_feed, strip_tags
from fresh_web.fetcher import FetchError
from fresh_web.ratelimit import HostRateLimiter
from fresh_web.robots import RobotsPolicy, build_parser

from .helpers import FakeFetcher, fixture_text, temp_dir


class FeedTests(unittest.TestCase):
    def test_rss_with_namespaced_fields(self):
        items = parse_feed(fixture_text("bing_news.rss"))
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].title, "Grid-scale solar storage record set in Nevada")
        self.assertIn("apiclick.aspx", items[0].link)
        self.assertEqual(items[0].date.isoformat(), "2026-11-20T14:36:47+00:00")
        self.assertTrue(items[0].summary.endswith("said …"))

    def test_google_source_element(self):
        items = parse_feed(fixture_text("google_news.rss"))
        self.assertEqual(items[0].source, "Example News")
        self.assertEqual(items[0].source_url, "https://www.example-news.test")
        self.assertEqual(items[0].summary, "Grid-scale solar storage record set in Nevada Example News")

    def test_atom(self):
        items = parse_feed(fixture_text("feed_atom.xml"))
        self.assertEqual([i.link for i in items], ["https://blog.example.test/posts/parser-v2", "https://blog.example.test/posts/outage"])
        self.assertEqual(items[0].title, "Shipping v2 of our parser")
        self.assertEqual(items[0].summary, "We rewrote the parser for 3x speed.")
        self.assertEqual(items[1].date.isoformat(), "2026-10-30T07:00:00+00:00")

    def test_malformed_feed_uses_lenient_parser(self):
        items = parse_feed(fixture_text("feed_malformed.rss"))
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].title, "Tom & Jerry return")
        self.assertEqual(items[0].summary, "Classic cartoon back on air.")
        self.assertEqual(items[1].link, "https://example.test/second")
        self.assertEqual(items[1].date.date().isoformat(), "2026-11-16")

    def test_entity_bomb_is_not_expanded(self):
        start = time.monotonic()
        items = parse_feed(fixture_text("feed_entity_bomb.xml"))
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertTrue(all(len(i.title) < 100 for i in items))

    def test_garbage(self):
        for text in ["", "not xml", "<rss><channel>", "<<<"]:
            self.assertIsInstance(parse_feed(text), list)

    def test_helpers(self):
        self.assertTrue(is_feed(fixture_text("feed_atom.xml")))
        self.assertFalse(is_feed("<html><body>hi</body></html>"))
        self.assertEqual(strip_tags("<p>a &amp; <b>b</b></p>"), "a & b")


class CacheTests(unittest.TestCase):
    def test_roundtrip_ttl_and_disable(self):
        with temp_dir() as d:
            cache = DiskCache(Path(d), enabled=True)
            cache.set("ns", "key", {"a": [1, 2], "u": "ünï"})
            self.assertEqual(cache.get("ns", "key", ttl=60), {"a": [1, 2], "u": "ünï"})
            self.assertIsNone(cache.get("ns", "other", ttl=60))
            self.assertIsNone(cache.get("ns", "key", ttl=0))
            path = cache._path("ns", "key")
            old = time.time() - 120
            os.utime(path, (old, old))
            record = json.loads(path.read_text(encoding="utf-8"))
            record["t"] = old
            path.write_text(json.dumps(record), encoding="utf-8")
            self.assertIsNone(cache.get("ns", "key", ttl=60))
            off = DiskCache(Path(d), enabled=False)
            off.set("ns", "k2", 1)
            self.assertIsNone(off.get("ns", "k2", ttl=60))

    def test_corrupt_file_is_a_miss(self):
        with temp_dir() as d:
            cache = DiskCache(Path(d))
            cache.set("ns", "key", 1)
            cache._path("ns", "key").write_text("{not json", encoding="utf-8")
            self.assertIsNone(cache.get("ns", "key", ttl=60))

    def test_prune_respects_size_cap(self):
        with temp_dir() as d:
            cache = DiskCache(Path(d), max_mb=1)
            blob = "x" * 200_000
            for i in range(10):
                cache.set("ns", f"k{i}", blob)
                path = cache._path("ns", f"k{i}")
                t = time.time() - 100 + i
                os.utime(path, (t, t))
            cache.prune()
            total = sum(p.stat().st_size for p in Path(d).rglob("*.json"))
            self.assertLessEqual(total, 1024 * 1024)
            self.assertIsNotNone(cache.get("ns", "k9", ttl=1e9))  # newest survive
            self.assertIsNone(cache.get("ns", "k0", ttl=1e9))

    def test_unwritable_dir_does_not_raise(self):
        with temp_dir() as d:
            blocker = Path(d) / "file"
            blocker.write_text("x")
            cache = DiskCache(blocker / "sub")
            cache.set("ns", "k", 1)
            self.assertIsNone(cache.get("ns", "k", 60))

    def test_clear(self):
        with temp_dir() as d:
            cache = DiskCache(Path(d))
            cache.set("a", "1", 1)
            cache.set("b", "2", 2)
            self.assertEqual(cache.clear(), 2)


class CacheSafetyTests(unittest.TestCase):
    HEX = "a" * 40

    def _age(self, path, days):
        old = time.time() - days * 86400
        os.utime(path, (old, old))

    def _foreign(self, d):
        files = []
        for rel in ("package.json", "proj/package.json", "ns/notes.json", "ns/" + "a" * 39 + ".json", "ns/deep/" + "b" * 40 + ".json"):
            f = Path(d) / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("{}", encoding="utf-8")
            self._age(f, 30)
            files.append(f)
        fresh = Path(d) / "new.json"
        fresh.write_text("{}", encoding="utf-8")
        files.append(fresh)
        return files

    def test_non_marker_nonempty_dir_refused(self):
        from fresh_web.cache import choose_cache_dir
        with temp_dir() as d, temp_dir() as default:
            files = self._foreign(d)
            cache = DiskCache(Path(d))
            self.assertFalse(cache.enabled)
            cache.set("ns", "k", 1)
            cache.prune()
            self.assertEqual(cache.clear(), 0)
            self.assertTrue(all(f.exists() for f in files))
            self.assertFalse((Path(d) / ".fresh-web-cache").exists())
            chosen, note = choose_cache_dir(Path(d), Path(default))
            self.assertEqual(chosen, Path(default))
            self.assertIn("not used", note)

    def test_foreign_files_survive_in_marked_cache(self):
        with temp_dir() as d:
            cache = DiskCache(Path(d))
            cache.set("ns", "key", 1)
            self.assertTrue((Path(d) / ".fresh-web-cache").exists())
            files = self._foreign(d)
            self._age(cache._path("ns", "key"), 30)
            cache.prune()
            self.assertFalse(cache._path("ns", "key").exists())
            self.assertTrue(all(f.exists() for f in files))
            cache.set("ns", "key2", 2)
            self.assertEqual(cache.clear(), 1)
            self.assertTrue(all(f.exists() for f in files))

    def test_symlinked_namespace_not_followed(self):
        with temp_dir() as d, temp_dir() as outside:
            cache = DiskCache(Path(d))
            cache.set("ns", "key", 1)
            victim = Path(outside) / (self.HEX + ".json")
            victim.write_text("{}", encoding="utf-8")
            self._age(victim, 30)
            link = Path(d) / "evil"
            try:
                os.symlink(outside, str(link), target_is_directory=True)
            except (OSError, NotImplementedError, AttributeError):
                self.skipTest("symlinks unavailable")
            cache.prune()
            cache.clear()
            self.assertTrue(victim.exists())

    def test_symlinked_cache_dir_refused(self):
        with temp_dir() as real, temp_dir() as base:
            link = Path(base) / "link"
            try:
                os.symlink(real, str(link), target_is_directory=True)
            except (OSError, NotImplementedError, AttributeError):
                self.skipTest("symlinks unavailable")
            self.assertFalse(DiskCache(link).enabled)

    def test_empty_and_legacy_dirs_accepted(self):
        with temp_dir() as d:
            self.assertTrue(DiskCache(Path(d)).enabled)
        with temp_dir() as d:
            f = Path(d) / "page" / (self.HEX + ".json")
            f.parent.mkdir()
            f.write_text("{}", encoding="utf-8")
            self.assertTrue(DiskCache(Path(d)).enabled)

    def test_legacy_cache_gets_a_marker_so_clear_and_prune_work(self):
        with temp_dir() as d:
            f = Path(d) / "page" / (self.HEX + ".json")
            f.parent.mkdir()
            f.write_text("{}", encoding="utf-8")
            cache = DiskCache(Path(d))
            self.assertTrue(cache.enabled)
            self.assertTrue((Path(d) / ".fresh-web-cache").exists())
            self.assertEqual(cache.clear(), 1)
            self.assertFalse(f.exists())

    def test_trusted_needs_own_uid_and_no_group_or_world_write(self):
        from types import SimpleNamespace
        from unittest import mock
        from fresh_web import cache as cache_mod
        mine = SimpleNamespace(st_uid=1000, st_mode=0o40700)
        with mock.patch.object(cache_mod, "_getuid", lambda: 1000):
            self.assertTrue(cache_mod._trusted(mine))
            self.assertTrue(cache_mod._trusted(SimpleNamespace(st_uid=1000, st_mode=0o40755)))
            self.assertFalse(cache_mod._trusted(SimpleNamespace(st_uid=1001, st_mode=0o40700)))
            self.assertFalse(cache_mod._trusted(SimpleNamespace(st_uid=1000, st_mode=0o40770)))
            self.assertFalse(cache_mod._trusted(SimpleNamespace(st_uid=1000, st_mode=0o40707)))
        with mock.patch.object(cache_mod, "_getuid", None):
            self.assertTrue(cache_mod._trusted(SimpleNamespace(st_uid=5, st_mode=0o40777)))

    def test_foreign_owned_marked_dir_refused_with_fallback(self):
        from unittest import mock
        from fresh_web import cache as cache_mod
        from fresh_web.cache import choose_cache_dir, vet_directory
        if cache_mod._getuid is None:
            self.skipTest("POSIX owners")
        with temp_dir() as d, temp_dir() as default:
            DiskCache(Path(d)).set("ns", "k", 1)
            self.assertIsNone(vet_directory(Path(d)))
            with mock.patch.object(cache_mod, "_getuid", lambda: os.getuid() + 1):
                self.assertIn("owned", vet_directory(Path(d)))
                self.assertFalse(DiskCache(Path(d)).enabled)
                chosen, note = choose_cache_dir(Path(d), Path(default))
                self.assertIsNone(chosen)  # the default is foreign-owned too under this uid
                self.assertIn("not used", note)

    def test_world_writable_dirs_tightened_and_foreign_namespace_ignored(self):
        from unittest import mock
        from fresh_web import cache as cache_mod
        if cache_mod._getuid is None:
            self.skipTest("POSIX modes")
        with temp_dir() as d:
            cache = DiskCache(Path(d))
            cache.set("ns", "k", 1)
            os.chmod(d, 0o777)
            os.chmod(str(Path(d) / "ns"), 0o777)
            self.assertTrue(DiskCache(Path(d)).enabled)  # ours: tightened, not refused
            self.assertEqual(os.stat(d).st_mode & 0o022, 0)
            self.assertEqual(cache.get("ns", "k", 60), 1)
            with mock.patch.object(cache_mod, "_getuid", lambda: os.getuid() + 1):
                self.assertEqual(cache.clear(), 0)  # a namespace not ours is never listed

    def test_unlink_refuses_a_swapped_namespace(self):
        if not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("POSIX")
        with temp_dir() as d, temp_dir() as outside:
            cache = DiskCache(Path(d))
            cache.set("ns", "key", 1)
            victim = Path(outside) / (self.HEX + ".json")
            victim.write_text("{}", encoding="utf-8")
            target = cache._path("ns", "key")
            entries = [p for p, _st in cache._entries()]
            os.rename(str(Path(d) / "ns"), str(Path(d) / "moved"))
            try:
                os.symlink(outside, str(Path(d) / "ns"), target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable")
            (Path(outside) / target.name).write_text("{}", encoding="utf-8")
            for p in entries:
                self.assertFalse(DiskCache._unlink(p))
            self.assertTrue((Path(outside) / target.name).exists())


class RateLimiterTests(unittest.TestCase):
    def test_spacing_per_host(self):
        clock = [100.0]
        slept = []

        def sleep(s):
            slept.append(s)
            clock[0] += s

        rl = HostRateLimiter(1.0, clock=lambda: clock[0], sleep=sleep)
        self.assertTrue(rl.acquire("a.test", 10))
        self.assertTrue(rl.acquire("a.test", 10))
        self.assertTrue(rl.acquire("b.test", 10))
        self.assertEqual(slept, [1.0])
        self.assertFalse(rl.acquire("a.test", 0.5))  # would need to wait 1s

    def test_disabled(self):
        rl = HostRateLimiter(0)
        self.assertTrue(all(rl.acquire("x", 0) for _ in range(5)))


class RobotsTests(unittest.TestCase):
    ROBOTS = "User-agent: *\nDisallow: /private/\n\nUser-agent: fresh-web\nDisallow: /no-bots/\nAllow: /\n"

    def test_parser(self):
        p = build_parser(self.ROBOTS)
        self.assertTrue(p.can_fetch("fresh-web", "https://s.test/public"))
        self.assertFalse(p.can_fetch("fresh-web", "https://s.test/no-bots/x"))
        self.assertTrue(build_parser(None).can_fetch("fresh-web", "https://s.test/anything"))

    def test_policy_with_fake_fetcher(self):
        fetcher = FakeFetcher({
            "https://s.test/robots.txt": (200, {"Content-Type": "text/plain"}, self.ROBOTS.encode()),
            "https://missing.test/robots.txt": (404, {"Content-Type": "text/html"}, b"nope"),
            "https://html.test/robots.txt": (200, {"Content-Type": "text/html"}, b"<html>Disallow: /</html>"),
        })
        policy = RobotsPolicy(DiskCache(None, enabled=False))
        policy.fetcher = fetcher
        self.assertIsNone(policy.check("https://s.test/ok", 5))
        self.assertIn("disallows", policy.check("https://s.test/no-bots/page", 5))
        self.assertIsNone(policy.check("https://missing.test/x", 5))
        self.assertIsNone(policy.check("https://html.test/x", 5))
        robots_calls = [u for u, _ in fetcher.calls if u == "https://s.test/robots.txt"]
        self.assertEqual(len(robots_calls), 1)  # memoised

    def test_unreachable_robots_txt_disallows_briefly(self):
        from fresh_web import robots

        fetcher = FakeFetcher({
            "https://err.test/robots.txt": (503, {"Content-Type": "text/html"}, b"busy"),
            "https://gone.test/robots.txt": (410, {"Content-Type": "text/plain"}, b"gone"),
            "https://loop.test/robots.txt": FetchError("redirects", "too many redirects (>5)"),
        })
        with temp_dir() as d:
            disk = DiskCache(Path(d))
            policy = RobotsPolicy(disk)
            policy.fetcher = fetcher
            # RFC 9309 2.3.1.4: 5xx -> complete disallow; 4xx -> allow all.
            reason = policy.check("https://err.test/page", 5)
            self.assertIn("could not be fetched (HTTP 503)", reason)
            self.assertIn("skipped for another 2 min", reason)
            self.assertIsNone(policy.check("https://gone.test/page", 5))
            self.assertIsNone(policy.check("https://loop.test/page", 5))
            self.assertIsNone(policy.check("https://err.test/robots.txt", 5))
            calls = len(fetcher.calls)
            # remembered, and the message counts down
            at, ttl, rules, why = policy._mem["https://err.test"]
            policy._mem["https://err.test"] = (at - 75, ttl, rules, why)
            self.assertIn("skipped for another 45 s", policy.check("https://err.test/other", 5))
            self.assertEqual(len(fetcher.calls), calls)  # remembered ...
            self.assertIsNone(disk.get("robots", "https://err.test", robots._TTL))  # ... in memory only
            # two minutes later the robots.txt is asked for again; now it answers
            policy._mem["https://err.test"] = (at - robots._UNREACHABLE_TTL - 1, ttl, rules, why)
            fetcher.routes["https://err.test/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nDisallow: /x\n")
            self.assertIsNone(policy.check("https://err.test/page", 5))
            self.assertEqual(len(fetcher.calls), calls + 1)

    def test_network_and_tls_failures_are_the_pages_own_error(self):
        # DNS/connection/TLS failures are not a robots.txt answer: the page (same host) gets that error,
        # with no robots wording and no FRESH_WEB_ROBOTS advice, and nothing is remembered.
        tls = FetchError("tls", "tls.test: TLS certificate could not be verified (unable to get local issuer certificate)")
        fetcher = FakeFetcher({"https://tls.test/robots.txt": tls})
        policy = RobotsPolicy(DiskCache(None, enabled=False))
        policy.fetcher = fetcher
        with self.assertRaises(FetchError) as caught:
            policy.check("https://tls.test/page", 10)
        self.assertEqual(caught.exception.kind, "tls")
        self.assertNotIn("FRESH_WEB_ROBOTS", str(caught.exception))
        with self.assertRaises(FetchError) as caught:
            policy.check("https://down.test/page", 10)  # no route: a network error
        self.assertEqual(caught.exception.kind, "network")
        self.assertEqual(policy._mem, {})
        fetcher.routes["https://down.test/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n")
        self.assertIsNone(policy.check("https://down.test/page", 10))  # the host is back: asked again at once

    def test_robots_redirect_is_held_to_the_requests_scope(self):
        # review #26: the robots.txt request followed its redirects with no scope check, so a scoped read could
        # still ask an excluded host for its robots.txt
        from fresh_web.fetcher import Fetcher
        from fresh_web.netguard import NetGuard

        from .helpers import test_config

        policy = RobotsPolicy(DiskCache(None, enabled=False))
        fetcher = Fetcher(test_config(), HostRateLimiter(0), NetGuard(False), robots_check=policy.check)
        policy.fetcher = fetcher
        asked = []

        def one(scheme, host, port, url, method, data, headers, cap, deadline):
            asked.append(url)
            if url == "https://in.test/robots.txt":
                return 302, {"location": "https://out.test/robots.txt"}, b"", False
            if url == "https://out.test/robots.txt":
                return 200, {"content-type": "text/plain"}, b"User-agent: *\nDisallow: /\n", False
            return 200, {"content-type": "text/plain"}, b"page", False

        fetcher._one = one
        out_of_scope = lambda url: "outside the scope" if "out.test" in url else None  # noqa: E731
        # review #30: the host's rules are unknown, so the host is skipped for the call (not "allow all")
        skipped = "robots.txt redirected outside the domain scope: https://in.test is skipped for this research call"
        with self.assertRaises(FetchError) as caught:
            fetcher.get("https://in.test/page", check_robots=True, url_check=out_of_scope)
        self.assertEqual((caught.exception.kind, str(caught.exception)), ("robots", skipped))
        self.assertEqual(asked, ["https://in.test/robots.txt"])  # out.test never asked, the page not read
        self.assertEqual(policy._mem, {})  # not remembered: a request without the scope reads it
        # ...but remembered for the same scope check, that is one research call (review #27): its next page on
        # the host does not ask for robots.txt again; another scope check (another call) does
        asked.clear()
        with self.assertRaises(FetchError) as caught:
            fetcher.get("https://in.test/other", check_robots=True, url_check=out_of_scope)
        self.assertEqual(str(caught.exception), skipped)
        self.assertEqual(asked, [])
        with self.assertRaises(FetchError):
            fetcher.get("https://in.test/page", check_robots=True, url_check=lambda url: out_of_scope(url))  # noqa: F821  (called before the del below; ruff does not see that)
        self.assertEqual(asked, ["https://in.test/robots.txt"])
        del out_of_scope
        import gc
        gc.collect()
        self.assertEqual(len(policy._out_of_scope), 0)  # gone with the call's scope check
        asked.clear()
        with self.assertRaises(FetchError) as caught:
            fetcher.get("https://in.test/page", check_robots=True)
        self.assertEqual(caught.exception.kind, "robots")
        self.assertEqual(asked, ["https://in.test/robots.txt", "https://out.test/robots.txt"])

    def test_only_a_full_length_robots_timeout_is_remembered(self):
        from fresh_web import robots

        fetcher = FakeFetcher({"https://slow.test/robots.txt": FetchError("timeout", "slow.test: timed out")})
        policy = RobotsPolicy(DiskCache(None, enabled=False))
        policy.fetcher = fetcher
        # the page had only 3 s left: a timeout on that budget is the page's timeout, not a robots verdict
        with self.assertRaises(FetchError) as caught:
            policy.check("https://slow.test/page", 3)
        self.assertEqual(caught.exception.kind, "timeout")
        self.assertIn("left of this request's time budget", str(caught.exception))
        self.assertEqual(fetcher.calls[-1][1]["timeout"], 3)
        self.assertEqual(policy._mem, {})
        # with a full budget robots.txt gets its own 8 s; no answer in that time -> disallow for 2 minutes
        reason = policy.check("https://slow.test/page", 15)
        self.assertEqual(fetcher.calls[-1][1]["timeout"], robots._ROBOTS_TIMEOUT)
        self.assertIn("no answer within 8 s", reason)
        self.assertIn("skipped for another 2 min", reason)
        self.assertIn("https://slow.test", policy._mem)

    def test_rfc9309_wildcards_and_end_anchor(self):
        p = build_parser("User-agent: *\nDisallow: /*.pdf$\nDisallow: /search*q=\nDisallow: /tmp/*/cache\n")
        allowed = ["https://s.test/doc.pdf?x=1", "https://s.test/pdf/", "https://s.test/search", "https://s.test/tmp/cache"]
        refused = ["https://s.test/files/doc.pdf", "https://s.test/search?q=1", "https://s.test/searching?a=1&q=2",
                   "https://s.test/tmp/a/b/cache/x"]
        for url in allowed:
            with self.subTest(url=url):
                self.assertTrue(p.can_fetch("fresh-web", url))
        for url in refused:
            with self.subTest(url=url):
                self.assertFalse(p.can_fetch("fresh-web", url))

    def test_rfc9309_longest_match_wins_and_allow_wins_ties(self):
        p = build_parser("User-agent: *\nAllow: /page\nDisallow: /*.php\nDisallow: /folder/\nAllow: /folder/public\n"
                         "Disallow: /tie\nAllow: /tie\n")
        self.assertTrue(p.can_fetch("fresh-web", "https://s.test/folder/public/x"))  # longer Allow beats Disallow
        self.assertFalse(p.can_fetch("fresh-web", "https://s.test/folder/private"))
        self.assertFalse(p.can_fetch("fresh-web", "https://s.test/page.php"))  # "/*.php" (6) beats "/page" (5)
        self.assertTrue(p.can_fetch("fresh-web", "https://s.test/tie/x"))  # equal length: Allow wins

    def test_rfc9309_groups(self):
        text = ("User-agent: FRESH-WEB\nDisallow: /a\n\nUser-agent: other\nUser-agent: fresh-web/2.0\nDisallow: /b\n\n"
                "User-agent: *\nDisallow: /\n")
        p = build_parser(text)
        self.assertFalse(p.can_fetch("fresh-web", "https://s.test/a"))  # case-insensitive agent match
        self.assertFalse(p.can_fetch("fresh-web", "https://s.test/b"))  # groups for the same agent are merged
        self.assertTrue(p.can_fetch("fresh-web", "https://s.test/c"))  # '*' does not apply when a group matches
        self.assertTrue(p.can_fetch("fresh-web", "https://s.test/robots.txt"))
        star = build_parser("User-agent: freshweb-clone\nDisallow: /\n\nUser-agent: *\nDisallow: /x # comment\nDisallow:\n")
        self.assertTrue(star.can_fetch("fresh-web", "https://s.test/y"))  # empty Disallow means nothing
        self.assertFalse(star.can_fetch("fresh-web", "https://s.test/x/1"))

    def test_rfc9309_percent_encoding_is_normalised(self):
        p = build_parser("User-agent: *\nDisallow: /café\nDisallow: /a%3cb\n")
        self.assertFalse(p.can_fetch("fresh-web", "https://s.test/caf%C3%A9/menu"))
        self.assertFalse(p.can_fetch("fresh-web", "https://s.test/a%3Cb"))

    def test_pathological_patterns_are_fast(self):
        import time

        p = build_parser("User-agent: *\n" + "Disallow: /" + "a*" * 200 + "b$\n")
        started = time.monotonic()
        self.assertTrue(p.can_fetch("fresh-web", "https://s.test/" + "a" * 5000))
        self.assertLess(time.monotonic() - started, 0.5)

    def test_disabled_policy(self):
        policy = RobotsPolicy(DiskCache(None, enabled=False), enabled=False)
        self.assertIsNone(policy.check("https://s.test/no-bots/x", 5))


if __name__ == "__main__":
    unittest.main()


class CacheConcurrencyTests(unittest.TestCase):
    def test_concurrent_first_writes_all_persist(self):
        import threading

        for _round in range(15):
            with temp_dir() as d:
                cache = DiskCache(Path(d))
                n = 16
                barrier = threading.Barrier(n)

                def work(i):
                    barrier.wait()
                    cache.set("ns", f"key{i}", {"i": i})

                threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                for i in range(n):
                    self.assertEqual(cache.get("ns", f"key{i}", 60), {"i": i})
