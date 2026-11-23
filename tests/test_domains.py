import json
import re
import unittest
from urllib.parse import parse_qs, urlsplit

from fresh_web.cache import DiskCache
from fresh_web.domains import (MAX_DOMAINS, DomainScope, host_matches, host_to_ascii, normalize_domain, parse_domains,
                                to_ascii)
from fresh_web.fetcher import FetchError, Fetcher, validate_url
from fresh_web.netguard import BlockedAddressError, NetGuard
from fresh_web.ratelimit import HostRateLimiter
from fresh_web.reader import Page, Reader
from fresh_web.research import run_research
from fresh_web.search import SearchOutcome, SearchResult
from fresh_web.search.ddg import DuckDuckGo
from fresh_web.search.engine import SearchEngine
from fresh_web.search.hn import HackerNews
from fresh_web.search.keyed import Brave, SearXNG, Tavily
from fresh_web.search.news import BingNews, GoogleNews
from fresh_web.tools import call_tool, format_research, format_search

from .helpers import FakeFetcher, fixture_bytes, test_config
from .test_research_tools import FakeRuntime

HTML = {"Content-Type": "text/html; charset=utf-8"}
XML = {"Content-Type": "application/rss+xml"}
JSON = {"Content-Type": "application/json"}


def _ddg_query(call) -> str:
    return parse_qs(call[1]["data"].decode())["q"][0]


class ValidationTests(unittest.TestCase):
    def test_valid_domains_are_normalised(self):
        self.assertEqual(parse_domains(["Python.org", "docs.python.org.", "python.org"], "include_domains"),
                         ("python.org", "docs.python.org"))
        self.assertEqual(parse_domains(["www.python.org"], "x"), ("python.org",))
        self.assertEqual(parse_domains(["www.org"], "x"), ("www.org",))  # "www" is the domain itself here
        self.assertEqual(parse_domains("python.org, rust-lang.org", "x"), ("python.org", "rust-lang.org"))
        self.assertEqual(parse_domains(None, "x"), ())
        self.assertEqual(parse_domains([], "x"), ())

    def test_invalid_domains_are_rejected_with_a_reason(self):
        for bad, needle in [
            ("https://python.org", "without a scheme"),
            ("//python.org", "without a scheme"),
            ("python.org/downloads", "no path"),
            ("python.org:8080", "no path, port"),
            ("user@python.org", "no path"),
            ("*.python.org", "no wildcards"),
            ("python org", "spaces"),
            ("python", "not a valid hostname"),
            ("-python.org", "not a valid hostname"),
            ("python-.org", "not a valid hostname"),
            ("py_thon.org", "not a valid hostname"),
            ("a..org", "not a valid hostname"),
            ("x" * 64 + ".org", "not a valid hostname"),
            ("", "must not be empty"),
            (5, "must be strings"),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError) as cm:
                normalize_domain(bad, "include_domains")
            self.assertIn(needle, str(cm.exception))
            self.assertIn("include_domains", str(cm.exception))
        with self.assertRaisesRegex(ValueError, f"at most {MAX_DOMAINS}"):
            parse_domains([f"d{i}.org" for i in range(MAX_DOMAINS + 1)], "exclude_domains")
        with self.assertRaisesRegex(ValueError, "must be an array"):
            parse_domains({"python.org": 1}, "exclude_domains")

    def test_idn_and_punycode_are_the_same_domain(self):
        self.assertEqual(normalize_domain("Bücher.de"), "xn--bcher-kva.de")
        self.assertEqual(normalize_domain("xn--bcher-kva.de"), "xn--bcher-kva.de")
        self.assertEqual(normalize_domain("BÜCHER。de"), "xn--bcher-kva.de")  # ideographic full stop
        self.assertEqual(to_ascii("bücher.de."), "xn--bcher-kva.de")
        self.assertEqual(to_ascii("XN--BCHER-KVA.DE"), "xn--bcher-kva.de")
        self.assertEqual(normalize_domain("Bücher.de"), "xn--bcher-kva.de")  # decomposed: NFC first

    def test_idna2008_keeps_sharp_s_and_final_sigma(self):
        # IDNA2003 (Python's "idna" codec) turned straße.de into strasse.de and ς into σ: other sites.
        self.assertEqual(normalize_domain("straße.de"), "xn--strae-oqa.de")
        self.assertEqual(to_ascii("Straße.de"), "xn--strae-oqa.de")
        self.assertFalse(host_matches("strasse.de", normalize_domain("straße.de")))
        self.assertEqual(to_ascii("σοφίας.gr"), "xn--kxae4bobt.gr")
        self.assertNotEqual(to_ascii("σοφίας.gr"), to_ascii("σοφίασ.gr"))
        # an excluded punycode domain still catches the Unicode host, and the other way round
        scope = DomainScope.of(exclude=["xn--strae-oqa.de"])
        self.assertFalse(scope.allows("https://straße.de/x"))
        self.assertTrue(scope.allows("https://strasse.de/x"))
        self.assertFalse(DomainScope.of(exclude=["straße.de"]).allows("https://www.xn--strae-oqa.de/"))

    def test_invisible_joiners_and_ip_literals_are_rejected(self):
        for bad in ("bü‍cher.de", "a‌b.de", "x☃.de", "bü­cher.de"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "not a valid hostname"):
                normalize_domain(bad, "include_domains")
        with self.assertRaisesRegex(ValueError, r"'bü\\u200dcher\.de'"):  # the invisible character is shown
            normalize_domain("bü‍cher.de", "include_domains")
        # A host with a joiner is not the domain without it (IDNA2003 deleted the joiner silently).
        self.assertFalse(host_matches("bü‍cher.de", "xn--bcher-kva.de"))
        for bad in ("127.0.0.1", "10.1", "192.168.0.1.", "[::1]", "::1", "2001:db8::1", "[fe80::1%eth0]"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "is an IP address"):
                normalize_domain(bad, "exclude_domains")
        self.assertEqual(normalize_domain("1password.com"), "1password.com")
        self.assertEqual(normalize_domain("123.example.org"), "123.example.org")


class MatchingTests(unittest.TestCase):
    def test_subdomains_match_and_look_alikes_do_not(self):
        self.assertTrue(host_matches("python.org", "python.org"))
        self.assertTrue(host_matches("docs.python.org", "python.org"))
        self.assertTrue(host_matches("a.b.python.org", "python.org"))
        self.assertTrue(host_matches("Docs.Python.ORG.", "python.org"))
        for host in ("evilpython.org", "python.org.evil.com", "python.org-evil.com", "notpython.org", "org", ""):
            with self.subTest(host=host):
                self.assertFalse(host_matches(host, "python.org"))
        self.assertFalse(host_matches("python.org", "docs.python.org"))

    def test_idn_hosts_match_in_either_spelling(self):
        domain = normalize_domain("bücher.de")
        self.assertTrue(host_matches("bücher.de", domain))
        self.assertTrue(host_matches("shop.xn--bcher-kva.de", domain))
        self.assertTrue(host_matches("xn--bcher-kva.de", normalize_domain("xn--bcher-kva.de")))
        self.assertFalse(host_matches("bucher.de", domain))
        scope = DomainScope.of(["xn--bcher-kva.de"])
        self.assertTrue(scope.allows("https://shop.bücher.de/x"))
        self.assertTrue(scope.allows("https://xn--bcher-kva.de/"))

    def test_scope_urls_exclude_wins_and_redirects(self):
        scope = DomainScope.of(["python.org"], ["docs.python.org"])
        self.assertTrue(scope.allows("https://www.python.org/downloads/"))
        self.assertTrue(scope.allows("https://peps.python.org:8443/pep-0008/"))
        self.assertFalse(scope.allows("https://docs.python.org/3/"))
        self.assertFalse(scope.allows("https://evilpython.org/"))
        self.assertFalse(scope.allows("https://python.org@evil.test/"))  # userinfo is not the host
        self.assertFalse(scope.allows("not a url"))
        # A Google News redirect is judged by its publisher.
        gn = SearchResult("t", "https://news.google.com/rss/articles/X",
                          extra={"redirect": True, "publisher_url": "https://www.python.org"})
        self.assertTrue(scope.allows(gn))
        self.assertFalse(DomainScope.of(["news.google.com"]).allows(gn))
        only_exclude = DomainScope.of(exclude=["wikipedia.org"])
        self.assertTrue(only_exclude.allows("https://python.org/"))
        self.assertFalse(only_exclude.allows("https://en.wikipedia.org/wiki/Python"))

    def test_impossible_scope_and_collapsed_entries(self):
        self.assertTrue(DomainScope.of(["docs.python.org"], ["python.org"]).impossible)
        self.assertFalse(DomainScope.of(["python.org"], ["docs.python.org"]).impossible)
        scope = DomainScope.of(["docs.python.org", "python.org", "rust-lang.org"])
        self.assertEqual(scope.include, ("python.org", "rust-lang.org"))
        self.assertFalse(DomainScope().active)

    def test_filter_counts_drops(self):
        results = [SearchResult("a", "https://python.org/a"), SearchResult("b", "https://evilpython.org/b"),
                   SearchResult("c", "https://docs.python.org/c")]
        kept, dropped = DomainScope.of(["python.org"]).filter(results)
        self.assertEqual([r.title for r in kept], ["a", "c"])
        self.assertEqual(dropped, 1)
        self.assertEqual(DomainScope().filter(results), (results, 0))


class QueryBuildingTests(unittest.TestCase):
    def test_queries_per_style(self):
        one = DomainScope.of(["python.org"], ["wikipedia.org"])
        two = DomainScope.of(["python.org", "rust-lang.org"], ["wikipedia.org"])
        self.assertEqual(one.queries("q", ""), ["q"])
        self.assertEqual(one.queries("q", "single"), ["q site:python.org -site:wikipedia.org"])
        self.assertEqual(one.queries("q", "or"), ["q site:python.org -site:wikipedia.org"])
        self.assertEqual(two.queries("q", "or"), ["q (site:python.org OR site:rust-lang.org) -site:wikipedia.org"])
        self.assertEqual(two.queries("q", "single"),
                         ["q site:python.org -site:wikipedia.org", "q site:rust-lang.org -site:wikipedia.org"])
        many = DomainScope.of([f"d{i}.org" for i in range(4)])
        self.assertEqual(many.queries("q", "single"), ["q"])  # over the per-backend budget: post-filter only
        self.assertEqual(DomainScope.of(exclude=["a.org", "b.org"]).queries("q", "single"), ["q -site:a.org -site:b.org"])
        # An included domain wholly covered by an exclusion is not queried.
        partly = DomainScope.of(["docs.python.org", "rust-lang.org"], ["python.org"])
        self.assertEqual(partly.queries("q", "or"), ["q site:rust-lang.org -site:python.org"])

    def test_duckduckgo_one_query_per_site(self):
        fetcher = FakeFetcher({"https://html.duckduckgo.com/html/": (200, HTML, fixture_bytes("ddg_results.html"))})
        ddg = DuckDuckGo(fetcher)
        ddg.search_scoped("asyncio", "any", 10, DomainScope.of(["python.org"], ["geeksforgeeks.org"]))
        self.assertEqual(_ddg_query(fetcher.calls[0]), "asyncio site:python.org -site:geeksforgeeks.org")
        fetcher.calls.clear()
        out = ddg.search_scoped("asyncio", "any", 10, DomainScope.of(["python.org", "superfastpython.com"]))
        self.assertEqual([_ddg_query(c) for c in fetcher.calls],
                         ["asyncio site:python.org", "asyncio site:superfastpython.com"])
        self.assertEqual([r.rank for r in out], list(range(1, len(out) + 1)))

    def test_news_and_keyed_backends(self):
        scope = DomainScope.of(["python.org", "lwn.net"], ["reddit.com"])
        bing = FakeFetcher({"https://www.bing.com/news/search": (200, XML, fixture_bytes("bing_news.rss"))})
        BingNews(bing).search_scoped("python", "any", 10, scope)
        self.assertEqual(parse_qs(urlsplit(bing.calls[0][0]).query)["q"][0],
                         "python (site:python.org OR site:lwn.net) -site:reddit.com")
        google = FakeFetcher({"https://news.google.com/rss/search": (200, XML, fixture_bytes("google_news.rss"))})
        GoogleNews(google).search_scoped("python", "day", 10, scope)
        self.assertEqual(parse_qs(urlsplit(google.calls[0][0]).query)["q"][0],
                         "python (site:python.org OR site:lwn.net) -site:reddit.com when:1d")
        brave = FakeFetcher({"https://api.search.brave.com/": (200, JSON, b'{"web":{"results":[]}}')})
        Brave(brave, "en-US", "K").search_scoped("python", "any", 10, scope)
        self.assertIn("(site:python.org OR site:lwn.net)", parse_qs(urlsplit(brave.calls[0][0]).query)["q"][0])
        tav = FakeFetcher({"https://api.tavily.com/": (200, JSON, b'{"results":[]}')})
        Tavily(tav, "en-US", "T").search_scoped("python", "any", 10, scope)
        payload = json.loads(tav.calls[0][1]["data"])
        self.assertEqual(payload["query"], "python")
        self.assertEqual(payload["include_domains"], ["python.org", "lwn.net"])
        self.assertEqual(payload["exclude_domains"], ["reddit.com"])
        # No site: support: the query goes out unchanged (results are post-filtered by the engine).
        hn = FakeFetcher({"https://hn.algolia.com/": (200, JSON, fixture_bytes("hn_search.json"))})
        HackerNews(hn).search_scoped("python", "any", 10, scope)
        self.assertEqual(parse_qs(urlsplit(hn.calls[0][0]).query)["query"][0], "python")
        sx = FakeFetcher({"http://127.0.0.1:8888/search": (200, JSON, b'{"results":[]}')})
        SearXNG(sx, "en-US", "http://127.0.0.1:8888").search_scoped("python", "any", 10, scope)
        self.assertEqual(parse_qs(urlsplit(sx.calls[0][0]).query)["q"][0], "python")


class _RecordingGuard(NetGuard):
    """Records the host names the fetcher asks to resolve and refuses them all (no network)."""

    def __init__(self):
        super().__init__(False)
        self.hosts = []

    def resolve(self, host, port):
        self.hosts.append(host)
        raise BlockedAddressError(f"host '{host}' is not reachable in tests")


class IdnHostTests(unittest.TestCase):
    """The scope check and the fetcher read a host name the same way (review #25): Python's own IDNA2003
    codec, which http.client and getaddrinfo use, maps full-width letters to ASCII, deletes soft hyphens and
    turns \u00df into ss, so a URL that passed `exclude example.com` could still reach example.com."""

    def test_host_to_ascii(self):
        self.assertEqual(host_to_ascii("\uff45xample.com"), "example.com")  # full-width e, as browsers map it
        self.assertEqual(host_to_ascii("B\u00fccher.de"), "xn--bcher-kva.de")
        self.assertEqual(host_to_ascii("stra\u00dfe.de"), "xn--strae-oqa.de")  # IDNA2008: not strasse.de
        # a trailing dot is dropped, as browsers drop it for SNI and the certificate check (review #26)
        self.assertEqual(host_to_ascii("Example.COM."), "example.com")
        self.assertEqual(host_to_ascii("B\u00fccher.de."), "xn--bcher-kva.de")
        for bad, char in (("ex\u00adample.com", "U+00AD (soft hyphen)"), ("exa\u200dmple.com", "U+200D (zero width joiner)"),
                          ("x\u2603.de", "U+2603 (snowman)"), ("\uff45x\uff0fample.com", "U+002F (solidus)"),
                          ("pa\u00b7la.cat", "U+00B7 (middle dot)"), ("ab\u30fbcd.jp", "U+30FB (katakana middle dot)")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "not a valid hostname: it has "):
                host_to_ascii(bad)
            with self.assertRaises(ValueError) as ctx:
                host_to_ascii(bad)
            self.assertIn(char, str(ctx.exception))  # the offending character, by name
            self.assertNotIn("such as", str(ctx.exception))
        with self.assertRaisesRegex(ValueError, r"'ex\\u00adample\.com'"):  # the invisible character is shown
            host_to_ascii("ex\u00adample.com")
        # all-ASCII hosts get the same label check (review #29); IP addresses are left to the address check
        for bad, char in (("a\\b.com", "U+005C (reverse solidus)"), ("a%41.com", "U+0025 (percent sign)"),
                          ("exa mple.com", "U+0020 (space)"), ("a!b.com", "U+0021 (exclamation mark)")):
            with self.subTest(bad=bad), \
                    self.assertRaisesRegex(ValueError, "not a valid hostname: it has " + re.escape(char)):
                host_to_ascii(bad)
        for ok in ("example.com", "my_host.example", "127.0.0.1", "::1", "2001:db8::1", "fe80::1%eth0"):
            self.assertEqual(host_to_ascii(ok), ok)

    def test_contexto_marks(self):
        # IDNA2008 allows some punctuation in context (RFC 5892 appendix A): the Catalan middle dot between two
        # l's, the katakana middle dot next to kana or kanji, the Greek keraia, the Hebrew geresh (review #26)
        self.assertEqual(host_to_ascii("il\u00b7lustracio.cat"), "xn--illustracio-6sa.cat")
        self.assertEqual(host_to_ascii("\u30cf\u30ed\u30fc\u30fb\u30ef\u30fc\u30eb\u30c9.jp"),
                         "xn--gdkl8fhk5egc.jp")
        self.assertTrue(host_to_ascii("\u0375\u03b1\u03b2.gr").startswith("xn--"))
        self.assertTrue(host_to_ascii("\u05d0\u05f3\u05d1.il").startswith("xn--"))
        self.assertEqual(normalize_domain("il\u00b7lustracio.cat"), "xn--illustracio-6sa.cat")
        self.assertFalse(DomainScope.of(exclude=["il\u00b7lustracio.cat"]).allows("https://IL\u00b7LUSTRACIO.cat/"))
        for bad in ("\u00b7la.cat", "l\u00b7.cat", "a\u00b7l.cat", "\u0375ab.gr", "\u05f3\u05d0.il", "ab\u30fb.jp"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "not a valid hostname: it has U\\+"):
                host_to_ascii(bad)
        with self.assertRaisesRegex(ValueError, r"U\+00AD \(soft hyphen\), which a hostname cannot contain"):
            normalize_domain("ex\u00adample.com", "exclude_domains")
        # review #27: the long-vowel mark is of no script (Common), so it does not license the middle dot (RFC 5892
        # A.7); Arabic-Indic and extended Arabic-Indic digits do not mix in one label (A.8, A.9)
        self.assertTrue(host_to_ascii("\u30a2\u30fb\u30fc.jp").startswith("xn--"))
        self.assertTrue(host_to_ascii("\u0628\u0661\u0662.eg").startswith("xn--"))
        self.assertTrue(host_to_ascii("\u0628\u06f1\u06f2.ir").startswith("xn--"))
        for bad, char in (("\u30fc\u30fb\u30fc.jp", "U+30FB"), ("\u0628\u0661\u06f2.eg", "U+0661"),
                          ("\u0628\u06f2\u0661.ir", "U+06F2")):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as ctx:
                    host_to_ascii(bad)
                self.assertIn(f"not a valid hostname: it has {char}", str(ctx.exception))
                with self.assertRaises(ValueError):
                    normalize_domain(bad)

    def test_empty_label_is_rejected(self):
        # review #27: one trailing dot is the root; two (or a leading one) leave an empty label
        for bad in ("example.com..", ".example.com", "example..com", "b\u00fccher.de.."):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "empty label"):
                    host_to_ascii(bad)
                with self.assertRaises(ValueError):
                    normalize_domain(bad)
                with self.assertRaises(FetchError) as ctx:
                    validate_url(f"https://{bad}/")
                self.assertEqual(ctx.exception.kind, "invalid_url")
        self.assertEqual(normalize_domain("example.com."), "example.com")
        self.assertFalse(DomainScope.of(include=["example.com"]).allows("https://example.com../"))

    def test_trailing_dot_host_is_fetched_without_it(self):
        self.assertEqual(validate_url("https://example.com./a")[1], "example.com")
        guard = _RecordingGuard()
        fetcher = Fetcher(test_config(), HostRateLimiter(0), guard)
        with self.assertRaises(FetchError):
            fetcher.get("https://Example.COM./")
        self.assertEqual(guard.hosts, ["example.com"])
        with self.assertRaises(FetchError) as ctx:
            validate_url("http://./")
        self.assertEqual(ctx.exception.kind, "invalid_url")

    def test_scope_judges_both_spellings(self):
        exclude = DomainScope.of(exclude=["example.com"])
        for url in ("https://\uff45xample.com/", "https://ex\u00adample.com/", "https://EX\u00adAMPLE.com/a",
                    "https://www.\uff45xample.com/"):
            with self.subTest(url=url):
                self.assertFalse(exclude.allows(url))
        include = DomainScope.of(["example.com"])
        self.assertTrue(include.allows("https://\uff45xample.com/"))  # both spellings are example.com
        self.assertFalse(include.allows("https://ex\u00adample.com/"))  # IDNA2008 has no such host
        # stra\u00dfe.de is xn--strae-oqa.de (IDNA2008) or strasse.de (IDNA2003): excluded if either is.
        self.assertFalse(DomainScope.of(exclude=["strasse.de"]).allows("https://stra\u00dfe.de/"))
        self.assertFalse(DomainScope.of(["strasse.de"]).allows("https://stra\u00dfe.de/"))
        self.assertTrue(DomainScope.of(["stra\u00dfe.de"]).allows("https://stra\u00dfe.de/"))
        # Ordinary internationalised hosts and Unicode paths still work.
        self.assertTrue(DomainScope.of(["b\u00fccher.de"]).allows("https://www.b\u00fccher.de/x"))
        self.assertTrue(DomainScope.of(["wikipedia.org"]).allows("https://de.wikipedia.org/wiki/Stra\u00dfe"))
        self.assertTrue(DomainScope.of(exclude=["example.com"]).allows("https://b\u00fccher.de/"))

    def test_fetcher_connects_to_the_checked_host(self):
        self.assertEqual(validate_url("https://\uff45xample.com/")[1], "example.com")
        self.assertEqual(validate_url("https://B\u00fccher.de/x")[1], "xn--bcher-kva.de")
        self.assertEqual(validate_url("https://de.wikipedia.org/wiki/Stra\u00dfe")[1], "de.wikipedia.org")
        with self.assertRaises(FetchError) as ctx:
            validate_url("https://ex\u00adample.com/")
        self.assertEqual(ctx.exception.kind, "invalid_url")
        self.assertIn("soft hyphen", str(ctx.exception))
        guard = _RecordingGuard()
        fetcher = Fetcher(test_config(), HostRateLimiter(0), guard)
        for url in ("http://\uff45xample.com/", "http://stra\u00dfe.de/", "http://b\u00fccher.de/stra\u00dfe"):
            with self.assertRaises(FetchError):
                fetcher.get(url)
        self.assertEqual(guard.hosts, ["example.com", "xn--strae-oqa.de", "xn--bcher-kva.de"])
        with self.assertRaises(FetchError) as ctx:
            fetcher.get("http://ex\u00adample.com/")
        self.assertEqual(ctx.exception.kind, "invalid_url")
        self.assertEqual(len(guard.hosts), 3)  # never resolved

    def test_web_read_rejects_a_soft_hyphen_host(self):
        guard = _RecordingGuard()
        rt = FakeRuntime([], {})
        rt.reader = Reader(test_config(), Fetcher(test_config(), HostRateLimiter(0), guard), DiskCache(None, enabled=False))
        text, err = call_tool(rt, "web_read", {"url": "https://ex\u00adample.com/"})
        self.assertTrue(err)
        self.assertIn("not a valid hostname", text)
        self.assertEqual(guard.hosts, [])
        text, err = call_tool(rt, "web_read", {"url": "https://\uff45xample.com/"})
        self.assertTrue(err)
        self.assertEqual(guard.hosts, ["example.com"])


class EngineScopeTests(unittest.TestCase):
    def routes(self):
        return {
            "https://html.duckduckgo.com/html/": (200, HTML, fixture_bytes("ddg_results.html")),
            "https://en.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json")),
        }

    def engine(self, fetcher, **cfg):
        return SearchEngine(test_config(**cfg), fetcher, DiskCache(None, enabled=False))

    def test_results_are_post_filtered_even_when_the_engine_ignores_site(self):
        fetcher = FakeFetcher(self.routes())  # the fixture ignores the site: operator
        outcome = self.engine(fetcher).search("asyncio taskgroup", include_domains=["python.org"])
        self.assertEqual([r.url for r in outcome.results], ["https://docs.python.org/3/library/asyncio-task.html"])
        self.assertEqual(outcome.dropped_domain, 2)
        self.assertEqual(outcome.include_domains, ("python.org",))
        self.assertIn("site:python.org", _ddg_query(fetcher.calls[0]))
        # Wikipedia cannot return python.org pages: not even tried as a fallback.
        self.assertFalse(any("wikipedia" in url for url, _ in fetcher.calls))
        outcome = self.engine(FakeFetcher(self.routes())).search("asyncio taskgroup", exclude_domains=["python.org"])
        self.assertNotIn("docs.python.org", " ".join(r.url for r in outcome.results))

    def test_wikipedia_is_primary_when_included(self):
        e = self.engine(FakeFetcher(self.routes()))
        primary, fallback = e.backends_for("web", "any", "transformer", DomainScope.of(["wikipedia.org"]))
        self.assertIn("wikipedia", [b.name for b in primary])
        primary, fallback = e.backends_for("web", "any", "what is a transformer", DomainScope.of(exclude=["wikipedia.org"]))
        self.assertNotIn("wikipedia", [b.name for b in primary + fallback])

    def test_impossible_scope_makes_no_request(self):
        fetcher = FakeFetcher(self.routes())
        outcome = self.engine(fetcher).search("x", include_domains=["docs.python.org"], exclude_domains=["python.org"])
        self.assertEqual(outcome.results, [])
        self.assertEqual(fetcher.calls, [])
        text = format_search(outcome)
        self.assertIn("also covered by exclude_domains", text)

    def test_scope_is_part_of_the_cache_key(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            e = SearchEngine(test_config(cache_enabled=True, cache_dir=tmp), FakeFetcher(self.routes()), DiskCache(Path(tmp), True))
            plain = e.search("asyncio taskgroup")
            scoped = e.search("asyncio taskgroup", include_domains=["python.org"])
            self.assertEqual(len(plain.results), 3)
            self.assertEqual(len(scoped.results), 1)
            again = e.search("asyncio taskgroup", include_domains=["python.org"])
            self.assertTrue(again.cached)
            self.assertEqual((again.include_domains, again.dropped_domain), (("python.org",), 2))
            # the same domains in another order are the same search
            e.search("asyncio taskgroup", include_domains=["python.org", "rust-lang.org"], exclude_domains=["a.org", "b.org"])
            swapped = e.search("asyncio taskgroup", include_domains=["rust-lang.org", "python.org"],
                               exclude_domains=["b.org", "a.org"])
            self.assertTrue(swapped.cached)

    def test_slow_site_queries_return_the_results_so_far(self):
        import threading
        import time

        from fresh_web.search.base import Backend

        release = threading.Event()

        class Slow(Backend):
            name = "slow"
            site_operators = "single"
            scoped_deadline = 0.3

            def search(self, query, freshness, limit):
                if "site:b.org" in query:
                    release.wait(5)  # the second site hangs past the deadline
                return [SearchResult(f"{query} {i}", f"https://{query.split('site:')[1]}/{i}") for i in range(2)]

        started = time.monotonic()
        try:
            out = Slow(FakeFetcher({})).search_scoped("q", "any", 10, DomainScope.of(["a.org", "b.org", "c.org"]))
        finally:
            release.set()
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual([r.url for r in out], ["https://a.org/0", "https://a.org/1"])
        self.assertEqual([r.rank for r in out], [1, 2])
        # The answer says it is incomplete (b.org timed out, c.org was never asked).
        self.assertEqual(out.note, "2 of 3 site queries timed out; results are incomplete")  # no bare reason (#26)

        class Hung(Slow):
            def search(self, query, freshness, limit):
                release.wait(5)
                return []

        release.clear()
        try:
            with self.assertRaisesRegex(Exception, "timed out"):
                Hung(FakeFetcher({})).search_scoped("q", "any", 10, DomainScope.of(["a.org", "b.org"]))
        finally:
            release.set()

    def test_partial_site_queries_are_reported_and_not_cached(self):
        import tempfile
        import threading
        from pathlib import Path

        from fresh_web.search.base import Backend, BackendError

        release = threading.Event()
        asked = []

        class Flaky(Backend):
            name = "duckduckgo"
            site_operators = "single"
            scoped_deadline = 0.5

            def search(self, query, freshness, limit):
                site = query.split("site:")[1].split()[0]
                asked.append(site)
                if site == "a.org":
                    raise BackendError("bot challenge")
                if site == "c.org" and not release.is_set():
                    release.wait(5)
                return [SearchResult(f"{site} page", f"https://{site}/x")]

        with tempfile.TemporaryDirectory() as tmp:
            e = SearchEngine(test_config(cache_enabled=True, cache_dir=tmp), FakeFetcher({}), DiskCache(Path(tmp), True))
            e.backends_for = lambda kind, freshness, query, scope=None: ([Flaky(e.fetcher)], [])
            try:
                out = e.search("q", include_domains=["a.org", "b.org", "c.org"])
            finally:
                release.set()
            self.assertEqual([r.url for r in out.results], ["https://b.org/x"])
            self.assertEqual(out.succeeded, {"duckduckgo": 1})
            self.assertEqual(out.failed, {"duckduckgo": "2 of 3 site queries failed or timed out: bot challenge; "
                                                        "results are incomplete"})
            text = format_search(out)
            self.assertIn("Failed: duckduckgo (2 of 3 site queries failed or timed out", text)
            # Not cached: the next call asks every site again and, with all of them answering, is complete.
            asked.clear()
            again = e.search("q", include_domains=["a.org", "b.org", "c.org"])
            self.assertFalse(again.cached)
            self.assertEqual(asked, ["a.org", "b.org", "c.org"])
            self.assertEqual(again.failed, {"duckduckgo": "1 of 3 site queries failed: bot challenge; "
                                                          "results are incomplete"})
            self.assertFalse(e.search("q", include_domains=["a.org", "b.org", "c.org"]).cached)

    def test_duckduckgo_stops_trying_endpoints_once_cancelled(self):
        fetcher = FakeFetcher({"https://html.duckduckgo.com/html/": (202, HTML, b"<html>challenge</html>"),
                               "https://lite.duckduckgo.com/lite/": (200, HTML, fixture_bytes("ddg_lite.html"))})
        ddg = DuckDuckGo(fetcher)
        ddg.cancel.set()  # the deadline passed while the first endpoint was being asked
        with self.assertRaisesRegex(Exception, "bot challenge"):
            ddg.search("q", "any", 10)
        self.assertEqual([url for url, _ in fetcher.calls], ["https://html.duckduckgo.com/html/"])
        self.assertTrue(DuckDuckGo(fetcher).search("q", "any", 10))  # not cancelled: lite is tried
        self.assertEqual(fetcher.calls[-1][0], "https://lite.duckduckgo.com/lite/")


class ToolScopeTests(unittest.TestCase):
    def test_invalid_domain_arguments_are_tool_errors(self):
        rt = FakeRuntime([], {})
        for name, args, needle in [
            ("web_search", {"query": "x", "include_domains": ["https://python.org/"]}, "without a scheme"),
            ("web_search", {"query": "x", "exclude_domains": 5}, "must be an array"),
            ("web_research", {"question": "x", "include_domains": ["*.python.org"]}, "no wildcards"),
            ("web_research", {"question": "x", "exclude_domains": [f"d{i}.org" for i in range(11)]}, "at most 10"),
        ]:
            with self.subTest(args=args):
                text, err = call_tool(rt, name, args)
                self.assertTrue(err)
                self.assertIn(needle, text)

    def test_empty_scoped_search_says_why(self):
        outcome = SearchOutcome("q", "web", "any", [], {"duckduckgo": 3}, include_domains=("python.org",), dropped_domain=3)
        text = format_search(outcome)
        self.assertIn("Domains: include python.org (with subdomains) · filtered out 3 result(s)", text)
        self.assertIn("No results from include_domains (python.org): 3 result(s) from other sites were filtered out.", text)
        outcome = SearchOutcome("q", "web", "any", [], {"duckduckgo": 2}, exclude_domains=("a.org",), dropped_domain=2)
        self.assertIn("No results left after exclude_domains (a.org) removed 2 result(s).", format_search(outcome))
        # Every backend failed: that is the reason, not the scope.
        outcome = SearchOutcome("q", "web", "any", [], {}, {"duckduckgo": "blocked"}, include_domains=("python.org",))
        self.assertIn("every backend failed", format_search(outcome))

    def test_research_filters_candidates_before_reading(self):
        text = "Python 3.15 was released on October 1, 2026 with a new JIT compiler and faster startup. " * 5
        results = [SearchResult("Wiki", "https://en.wikipedia.org/wiki/Python"),
                   SearchResult("Look-alike", "https://evilpython.org/news"),
                   SearchResult("Notes", "https://docs.python.org/3/whatsnew/3.15.html")]
        # Only the in-scope page exists: reading any other URL would show up as a failure.
        pages = {results[2].url: Page(url=results[2].url, final_url=results[2].url, status=200, content_type="text/html",
                                      kind="html", text=text, title="What's New In Python 3.15")}
        rt = FakeRuntime(results, pages)
        res = run_research(rt, "When was Python 3.15 released?", kind="web", include_domains=["python.org"],
                           exclude_domains=["wikipedia.org"])
        self.assertEqual(rt.search.domains, (("python.org",), ("wikipedia.org",)))
        self.assertEqual([s.result.url for s in res.sources], [results[2].url])
        self.assertEqual(res.failures, [])
        self.assertEqual(res.dropped_domain, 2)
        out = format_research(res)
        self.assertIn("Domains: include python.org · exclude wikipedia.org (with subdomains) · filtered out 2", out)
        self.assertNotIn("evilpython.org", out)

    def test_research_does_not_cite_a_redirect_out_of_scope(self):
        text = "Python 3.15 was released on October 1, 2026 with a new JIT compiler and faster startup. " * 5
        results = [SearchResult("Moved", "https://python.org/old-news"),
                   SearchResult("Notes", "https://docs.python.org/3/whatsnew/3.15.html")]

        def at(url, final):
            return Page(url=url, final_url=final, status=200, content_type="text/html", kind="html", text=text,
                        title="What's New In Python 3.15")

        pages = {results[0].url: at(results[0].url, "https://www.evil.example/landing"),
                 results[1].url: at(results[1].url, "https://docs.python.org/3/whatsnew/3.15.html")}
        res = run_research(FakeRuntime(results, pages), "When was Python 3.15 released?", kind="web",
                           include_domains=["python.org"])
        self.assertEqual([s.result.url for s in res.sources], [results[1].url])
        self.assertEqual([(c.url, why) for c, why in res.failures],
                         [(results[0].url, "redirected outside the domain scope (to evil.example)")])
        self.assertNotIn("evil.example/landing", format_research(res))
        # Excluded domains too; without a scope a redirect is followed and cited as before.
        res = run_research(FakeRuntime(results, pages), "When was Python 3.15 released?", kind="web",
                           exclude_domains=["evil.example"])
        self.assertEqual([c.url for c, _ in res.failures], [results[0].url])
        res = run_research(FakeRuntime(results, pages), "When was Python 3.15 released?", kind="web")
        self.assertEqual(len(res.sources), 2)
        self.assertEqual(res.failures, [])

    def test_research_checks_every_redirect_hop_before_it_is_fetched(self):
        text = "Python 3.15 was released on October 1, 2026 with a new JIT compiler and faster startup. " * 5
        results = [SearchResult("Moved", "https://python.org/old-news"),
                   SearchResult("Notes", "https://docs.python.org/3/whatsnew/3.15.html")]
        hops = {results[0].url: ["https://www.python.org/old-news", "https://evil.example/landing"],
                results[1].url: []}
        checked = []

        class HopReader:
            """Follows a scripted redirect chain, asking url_check about each hop as the fetcher does."""

            def read(self, url, links="dedupe", use_cache=True, timeout=None, url_check=None):
                for hop in [url] + hops[url]:
                    reason = url_check(hop) if url_check else None
                    checked.append(hop)
                    if reason:
                        raise FetchError("scope", reason)
                final = ([url] + hops[url])[-1]
                return Page(url=url, final_url=final, status=200, content_type="text/html", kind="html", text=text,
                            title="What's New In Python 3.15")

        rt = FakeRuntime(results, {})
        rt.reader = HopReader()
        res = run_research(rt, "When was Python 3.15 released?", kind="web", include_domains=["python.org"])
        self.assertEqual([s.result.url for s in res.sources], [results[1].url])
        self.assertEqual([(c.url, why) for c, why in res.failures],
                         [(results[0].url, "redirected outside the domain scope (to evil.example)")])
        self.assertIn("https://evil.example/landing", checked)  # refused when checked, before being fetched
        # Without a scope no check is passed and the redirect is followed.
        checked.clear()
        res = run_research(rt, "When was Python 3.15 released?", kind="web")
        self.assertEqual(len(res.sources), 2)

    def test_research_with_nothing_in_scope_says_so(self):
        results = [SearchResult("Wiki", "https://en.wikipedia.org/wiki/Python")]
        res = run_research(FakeRuntime(results, {}), "python release", kind="web", include_domains=["python.org"])
        self.assertEqual((res.sources, res.failures, res.unread), ([], [], []))
        out = format_research(res)
        self.assertIn("No sources from include_domains (python.org): 1 result(s) from other sites were filtered out.", out)
        self.assertNotIn("No sources could be read.", out)


if __name__ == "__main__":
    unittest.main()
