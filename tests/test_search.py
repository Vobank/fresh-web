import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fresh_web.cache import DiskCache
from fresh_web.fetcher import FetchError
from fresh_web.search.base import Backend, BackendError, BlockedError, SearchResult
from fresh_web.search.bing import BingWeb, bing_web_target, parse_bing_results
from fresh_web.search.health import BackendHealth, cooldown_for
from fresh_web.search.ddg import DuckDuckGo, ddg_region, parse_html_results, parse_lite_results, unwrap
from fresh_web.search.engine import SearchEngine, rank
from fresh_web.search.hn import HackerNews
from fresh_web.search.keyed import Brave, SearXNG, Tavily
from fresh_web.search.news import BingNews, GoogleNews, bing_target
from fresh_web.search.wikipedia import Wikipedia, lang_for_query

from .helpers import FakeFetcher, fixture_bytes, fixture_text, test_config

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)
HTML = {"Content-Type": "text/html; charset=utf-8"}
XML = {"Content-Type": "application/rss+xml"}
JSON = {"Content-Type": "application/json"}


class DuckDuckGoTests(unittest.TestCase):
    def test_parse_html_results(self):
        results = parse_html_results(fixture_text("ddg_results.html"))
        self.assertEqual([r.url for r in results], [
            "https://docs.python.org/3/library/asyncio-task.html",
            "https://superfastpython.com/asyncio-taskgroup/",
            "https://www.geeksforgeeks.org/python/python-taskgroups-with-asyncio/?utm_source=ddg",
        ])  # ad skipped, uddg unwrapped, javascript: dropped
        self.assertEqual(results[0].title, "Coroutines and tasks — Python 3.15 documentation")
        self.assertIn("asyncio.TaskGroup.create_task()", results[0].snippet)
        self.assertEqual(results[1].date.date().isoformat(), "2026-11-19")
        self.assertNotIn("​", results[2].snippet)
        self.assertEqual([r.rank for r in results], [1, 2, 3])

    def test_parse_lite(self):
        results = parse_lite_results(fixture_text("ddg_lite.html"))
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].title, "Write-Ahead Logging - SQLite")
        self.assertEqual(results[1].date.date().isoformat(), "2026-10-02")

    def test_unwrap_and_region(self):
        self.assertIsNone(unwrap("https://duckduckgo.com/y.js?ad=1"))
        self.assertEqual(unwrap("//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.test%2Fx"), "https://a.test/x")
        self.assertIsNone(unwrap("//duckduckgo.com/l/?uddg=javascript%3Aalert(1)"))
        self.assertEqual(ddg_region("en-US"), "us-en")
        self.assertEqual(ddg_region("de-DE"), "de-de")

    def test_backend_sends_freshness_and_falls_back_to_lite_when_blocked(self):
        fetcher = FakeFetcher({
            "https://html.duckduckgo.com/html/": (200, HTML, fixture_bytes("ddg_blocked.html")),
            "https://lite.duckduckgo.com/lite/": (200, HTML, fixture_bytes("ddg_lite.html")),
        })
        results = DuckDuckGo(fetcher).search("sqlite wal", "week", 5)
        self.assertEqual(len(results), 2)
        body = fetcher.calls[0][1]["data"].decode()
        self.assertIn("df=w", body)
        self.assertIn("kl=us-en", body)

    def test_backend_reports_block(self):
        fetcher = FakeFetcher({
            "https://html.duckduckgo.com/html/": (202, HTML, fixture_bytes("ddg_blocked.html")),
            "https://lite.duckduckgo.com/lite/": (200, HTML, fixture_bytes("ddg_blocked.html")),
        })
        with self.assertRaises(BackendError) as ctx:
            DuckDuckGo(fetcher).search("x", "any", 5)
        self.assertEqual(str(ctx.exception), "bot challenge")  # once, not once per endpoint

    def test_layout_change_is_reported(self):
        fetcher = FakeFetcher({"https://": (200, HTML, b"<html><body><div class='new-layout'>results</div></body></html>")})
        with self.assertRaises(BackendError) as ctx:
            DuckDuckGo(fetcher).search("x", "any", 5)
        self.assertIn("layout may have changed", str(ctx.exception))


class NewsTests(unittest.TestCase):
    def test_bing(self):
        fetcher = FakeFetcher({"https://www.bing.com/news/search": (200, XML, fixture_bytes("bing_news.rss"))})
        results = BingNews(fetcher).search("solar", "day", 10)
        self.assertEqual(results[0].url, "https://www.example-news.test/energy/solar-storage-record?utm_source=bing")
        self.assertEqual(results[0].source, "Example News")
        self.assertIn("qft=interval%3D%227%22", fetcher.calls[0][0])
        self.assertIn("mkt=en-US", fetcher.calls[0][0])

    def test_bing_target(self):
        self.assertEqual(bing_target("http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fa.test%2f&c=1"), "https://a.test/")
        self.assertEqual(bing_target("https://a.test/x"), "https://a.test/x")

    def test_google(self):
        fetcher = FakeFetcher({"https://news.google.com/rss/search": (200, XML, fixture_bytes("google_news.rss"))})
        results = GoogleNews(fetcher).search("solar", "day", 10)
        self.assertEqual(results[0].title, "Grid-scale solar storage record set in Nevada")
        self.assertEqual(results[0].source, "Example News")
        self.assertTrue(results[0].extra["redirect"])
        self.assertIn("solar+when%3A1d", fetcher.calls[0][0])

    def test_non_rss_is_error(self):
        fetcher = FakeFetcher({"https://": (200, HTML, b"<html>captcha</html>")})
        with self.assertRaises(BackendError):
            BingNews(fetcher).search("x", "any", 5)
        with self.assertRaises(BackendError):
            GoogleNews(fetcher).search("x", "any", 5)


class ApiBackendTests(unittest.TestCase):
    def test_hn(self):
        fetcher = FakeFetcher({"https://hn.algolia.com/": (200, JSON, fixture_bytes("hn_search.json"))})
        results = HackerNews(fetcher).search("async", "week", 10)
        self.assertEqual(len(results), 3)  # empty title dropped
        self.assertEqual(results[0].title, "Why we moved our async stack to io_uring")  # popular first
        ask = [r for r in results if r.title.startswith("Ask HN")][0]
        self.assertEqual(ask.title, "Ask HN: Best way to learn <async> Rust?")
        self.assertEqual(ask.url, "https://news.ycombinator.com/item?id=50450003")
        self.assertIn("I keep getting lost in Pin.", ask.snippet)
        self.assertIn("numericFilters=created_at_i%3E", fetcher.calls[0][0])
        self.assertNotIn("optionalWords", fetcher.calls[0][0])

    def test_hn_question_words_are_optional(self):
        # Algolia requires every query word: a story titled "Rust 1.95 released" must still match the question.
        fetcher = FakeFetcher({"https://hn.algolia.com/": (200, JSON, fixture_bytes("hn_search.json"))})
        HackerNews(fetcher).search("What is the latest Rust release?", "any", 10)
        params = parse_qs(urlsplit(fetcher.calls[0][0]).query)
        self.assertEqual(params["query"], ["What is the latest Rust release?"])
        self.assertEqual(params["optionalWords"], ["What,is,the,latest"])
        HackerNews(fetcher).search("¿Cuál es la última versión de Rust?", "any", 10)
        self.assertEqual(parse_qs(urlsplit(fetcher.calls[1][0]).query)["optionalWords"], ["Cuál,es,la,última,de"])
        HackerNews(fetcher).search("C++ modules", "any", 10)  # nothing optional
        self.assertNotIn("optionalWords", fetcher.calls[2][0])

    def test_short_topic_words_are_not_optional(self):
        from fresh_web.research import optional_words

        # "C" and "7" are dropped from the topic terms for being short, but they are the topic.
        self.assertEqual(optional_words("C vs Rust"), ["vs"])
        self.assertEqual(optional_words("Windows 7 end of life"), ["of"])
        self.assertEqual(optional_words("Is X a good idea"), ["Is", "a"])
        self.assertEqual(optional_words("Qual é a capital do Brasil?"), ["Qual", "é", "a", "do"])

    def test_wikipedia(self):
        fetcher = FakeFetcher({"https://en.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json"))})
        results = Wikipedia(fetcher).search("transformer", "any", 5)
        self.assertEqual(results[0].url, "https://en.wikipedia.org/wiki/Transformer_(deep_learning)")
        self.assertEqual(results[0].snippet, "A transformer is a deep learning architecture based on attention")
        self.assertTrue(results[0].extra["date_is_last_edit"])
        self.assertEqual(Wikipedia(fetcher, lang="evil.com/x").lang, "en")

    def test_wikipedia_language_follows_the_query_script(self):
        for query, configured, lang in (("transformer", "en", "en"), ("Transformer Architektur", "de", "de"),
                                        ("Население Токио", "en", "ru"), ("Населення Києва", "en", "uk"),
                                        ("Населення Києва", "ru", "uk"), ("Население Минска", "be", "be"),
                                        ("東京の人口", "en", "ja"), ("北京人口", "en", "zh"), ("東京都", "ja", "ja"),
                                        ("서울 인구", "en", "ko"), ("عدد سكان القاهرة", "en", "ar"),
                                        ("جمعیت تهران چقدر است", "en", "fa"), ("ירושלים", "en", "he"),
                                        ("Αθήνα πληθυσμός", "en", "el"), ("दिल्ली की जनसंख्या", "en", "hi"),
                                        ("กรุงเทพ", "en", "th"), ("value of π in math", "en", "en"),
                                        ("Python 3.15 что нового", "en", "ru")):
            self.assertEqual(lang_for_query(query, configured), lang, query)
        fetcher = FakeFetcher({"https://ru.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json"))})
        results = Wikipedia(fetcher, lang="en").search("Население Токио", "any", 5)
        self.assertTrue(fetcher.calls[0][0].startswith("https://ru.wikipedia.org/w/api.php?"))
        self.assertTrue(results[0].url.startswith("https://ru.wikipedia.org/wiki/"))

    def test_wikipedia_language_follows_a_latin_script_question(self):
        for query, configured, lang in (("¿Cuál es la capital de Australia?", "en", "es"),
                                        ("Quelle est la capitale de l'Australie ?", "en", "fr"),
                                        ("Qual é a população do Brasil?", "en", "pt"), ("Qual é a capital do Brasil?", "en", "pt"),
                                        ("Wie viele Einwohner hat Berlin?", "en", "de"),
                                        ("Chi ha scritto la Divina Commedia", "en", "it"),
                                        ("İstanbul'un nüfusu ne kadar?", "en", "tr"),
                                        ("Ile mieszkańców ma Wrocław?", "en", "pl"),
                                        ("Kto wygrał wybory prezydenckie w Polsce?", "de", "pl"),
                                        ("Wie viele Einwohner hat Berlin?", "de", "de"),
                                        # English questions, and words that are also English, keep the configured one.
                                        ("La Liga top scorer 2026", "en", "en"), ("Die Hard filming location", "en", "en"),
                                        ("Les Misérables cast", "fr", "fr"), ("Transformer Architektur", "de", "de"),
                                        ("Kim Jong Un age", "en", "en")):
            self.assertEqual(lang_for_query(query, configured), lang, query)
        fetcher = FakeFetcher({"https://es.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json"))})
        results = Wikipedia(fetcher, lang="en").search("¿Cuántos habitantes tiene Madrid?", "any", 5)
        self.assertTrue(fetcher.calls[0][0].startswith("https://es.wikipedia.org/w/api.php?"))
        self.assertTrue(results[0].url.startswith("https://es.wikipedia.org/wiki/"))

    def test_one_accented_foreign_word_does_not_make_an_english_question_foreign(self):
        from fresh_web.research import tokenize

        for query, lang in (("What is the population of São Paulo?", "en"), ("Who composed Für Elise", "en"),
                            ("What is São Tomé and Príncipe", "en"), ("What is the meaning of Deutschland über alles", "en"),
                            ("What does qué pasa mean", "en"),
                            # Real Portuguese and German questions are still recognised.
                            ("Quem ganhou a eleição presidencial?", "pt"), ("Quantos são os estados do Brasil?", "pt"),
                            ("Qual é a população de São Paulo?", "pt"), ("Wer ist der Bürgermeister von München?", "de"),
                            ("Wann wurde Für Elise komponiert?", "de")):
            self.assertEqual(lang_for_query(query, "en"), lang, query)
        # "São" is part of the name, not a dropped Portuguese verb.
        self.assertEqual(tokenize("What is the population of São Paulo?", query=True), ["population", "sao", "paulo"])
        self.assertEqual(tokenize("São Paulo F1 Grand Prix 2026", query=True)[:2], ["sao", "paulo"])

    def test_bad_json_and_http_errors(self):
        for route, needle in [((200, JSON, b"not json"), "not JSON"), ((429, JSON, b"{}"), "429"), ((403, JSON, b"{}"), "denied"),
                              ((500, JSON, b"{}"), "HTTP 500"), ((200, JSON, b'{"x": 1}'), "unexpected")]:
            with self.subTest(needle=needle):
                with self.assertRaises(BackendError) as ctx:
                    HackerNews(FakeFetcher({"https://": route})).search("x", "any", 5)
                self.assertIn(needle, str(ctx.exception))

    def test_keyed_backends_send_auth(self):
        brave = FakeFetcher({"https://api.search.brave.com/": (200, JSON, b'{"web":{"results":[{"title":"T","url":"https://b.test/","description":"<b>d</b>","page_age":"2026-11-20T00:00:00"}]}}')})
        r = Brave(brave, "en-US", "KEY").search("q", "week", 5)
        self.assertEqual(r[0].snippet, "d")
        self.assertEqual(brave.calls[0][1]["headers"]["X-Subscription-Token"], "KEY")
        self.assertIn("freshness=pw", brave.calls[0][0])
        tav = FakeFetcher({"https://api.tavily.com/": (200, JSON, b'{"results":[{"title":"T","url":"https://t.test/","content":"c","published_date":"2026-11-19"}]}')})
        r = Tavily(tav, "en-US", "TK", news=True).search("q", "day", 5)
        self.assertEqual(r[0].date.date().isoformat(), "2026-11-19")
        self.assertEqual(tav.calls[0][1]["headers"]["Authorization"], "Bearer TK")
        self.assertIn(b'"topic": "news"', tav.calls[0][1]["data"])
        sx = FakeFetcher({"http://127.0.0.1:8888/search": (200, JSON, b'{"results":[{"title":"S","url":"https://s.test/","content":"x"}]}')})
        r = SearXNG(sx, "en-US", "http://127.0.0.1:8888/").search("q", "month", 5)
        self.assertEqual(r[0].url, "https://s.test/")
        self.assertIn("time_range=month", sx.calls[0][0])


def sr(title, url, backend, rank_, date=None, **extra):
    return SearchResult(title=title, url=url, snippet="s", date=date, source="", backend=backend, rank=rank_, extra=extra)


class StubBackend(Backend):
    def __init__(self, name, native=False, weight=1.0):
        self.name, self.native_freshness, self.weight = name, native, weight


class RankTests(unittest.TestCase):
    def test_dedupe_by_canonical_url_and_vote_boost(self):
        raw = [
            sr("A", "https://a.test/x?utm_source=1", "b1", 2),
            sr("B", "https://b.test/", "b1", 1),
            sr("A again", "http://www.a.test/x", "b2", 1),
        ]
        out, dropped = rank(raw, "any", "web", {"b1": StubBackend("b1"), "b2": StubBackend("b2")}, NOW)
        self.assertEqual([r.url for r in out], ["https://a.test/x?utm_source=1", "https://b.test/"])
        self.assertEqual(out[0].extra["backends"], ["b1", "b2"])
        self.assertEqual(dropped, 0)

    def test_google_redirect_merges_into_direct_link_by_title(self):
        title = "Grid-scale solar storage record set in Nevada"
        raw = [
            sr(title, "https://news.google.com/rss/articles/X", "google-news", 1, NOW, redirect=True),
            sr(title, "https://example-news.test/solar", "bing-news", 3, NOW),
        ]
        out, _ = rank(raw, "day", "news", {"google-news": StubBackend("google-news", True), "bing-news": StubBackend("bing-news", True)}, NOW)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].url, "https://example-news.test/solar")
        self.assertFalse(out[0].extra.get("redirect"))

    def test_freshness_drops_stale_and_prefers_recent(self):
        raw = [
            sr("old", "https://o.test/", "n", 1, NOW - timedelta(days=30)),
            sr("yesterday", "https://y.test/", "n", 3, NOW - timedelta(hours=20)),
            sr("hour", "https://h.test/", "n", 4, NOW - timedelta(hours=1)),
            sr("undated-native", "https://u.test/", "n", 2),
        ]
        out, dropped = rank(raw, "day", "news", {"n": StubBackend("n", native=True)}, NOW)
        self.assertEqual(dropped, 1)
        self.assertNotIn("old", [r.title for r in out])
        self.assertLess([r.title for r in out].index("hour"), [r.title for r in out].index("yesterday"))

    def test_wikipedia_edit_dates_are_not_publication_dates(self):
        raw = [sr("Wiki", "https://en.wikipedia.org/wiki/X", "wikipedia", 1, NOW - timedelta(days=400), date_is_last_edit=True)]
        out, dropped = rank(raw, "week", "web", {"wikipedia": StubBackend("wikipedia")}, NOW)
        self.assertEqual(len(out), 1)
        self.assertEqual(dropped, 0)


class EngineTests(unittest.TestCase):
    def routes(self):
        return {
            "https://html.duckduckgo.com/html/": (200, HTML, fixture_bytes("ddg_results.html")),
            "https://hn.algolia.com/": (200, JSON, fixture_bytes("hn_search.json")),
            "https://www.bing.com/news/search": (200, XML, fixture_bytes("bing_news.rss")),
            "https://news.google.com/rss/search": (200, XML, fixture_bytes("google_news.rss")),
            "https://en.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json")),
        }

    def engine(self, routes, **cfg):
        return SearchEngine(test_config(**cfg), FakeFetcher(routes), DiskCache(None, enabled=False))

    def test_kinds_select_backends(self):
        e = self.engine(self.routes())
        self.assertEqual(e.search("asyncio", "web").succeeded, {"duckduckgo": 3})
        self.assertEqual(set(e.search("async", "tech").succeeded), {"duckduckgo", "hackernews"})
        self.assertEqual(set(e.search("solar", "news").succeeded), {"bing-news", "google-news"})
        self.assertIn("wikipedia", e.search("what is a transformer", "web").succeeded)
        self.assertIn("bing-news", e.search("solar", "web", "day").succeeded)

    def test_partial_failure_is_reported(self):
        routes = self.routes()
        routes["https://news.google.com/rss/search"] = FetchError("timeout", "news.google.com: timed out")
        outcome = self.engine(routes).search("solar", "news", "any")
        self.assertIn("google-news", outcome.failed)
        self.assertIn("timed out", outcome.failed["google-news"])
        self.assertTrue(outcome.results)

    def test_wikipedia_fallback_when_primary_fails(self):
        routes = self.routes()
        routes["https://html.duckduckgo.com/html/"] = (503, HTML, b"")
        routes["https://lite.duckduckgo.com/lite/"] = (503, HTML, b"")
        outcome = self.engine(routes).search("transformer architecture", "web")
        self.assertIn("duckduckgo", outcome.failed)
        self.assertIn("wikipedia", outcome.succeeded)

    def test_backend_crash_is_contained(self):
        e = self.engine(self.routes())

        class Boom(Backend):
            name = "boom"

            def search(self, *a):
                raise RuntimeError("bug")

        with self.assertLogs("fresh_web.search", "ERROR"):
            raw, ok, failed = e._run([Boom(None)], "q", "any", 5)
        self.assertEqual(failed, {"boom": "internal error: RuntimeError"})

    def test_backend_filters_and_validation(self):
        e = self.engine(self.routes(), disabled_backends=frozenset({"google-news"}))
        self.assertEqual(set(e.search("solar", "news").succeeded), {"bing-news"})
        e = self.engine(self.routes(), enabled_backends=frozenset({"hackernews"}))
        self.assertEqual(set(e.search("async", "tech").succeeded), {"hackernews"})
        with self.assertRaises(ValueError):
            e.search("x", "news")  # nothing enabled for news
        for bad in [dict(query=" "), dict(query="x", kind="images"), dict(query="x", freshness="hour")]:
            with self.assertRaises(ValueError):
                e.search(**bad)

    def test_keyed_backends_join_when_configured(self):
        e = self.engine({}, brave_api_key="k", tavily_api_key="t", searxng_url="http://127.0.0.1:8888")
        names = [b.name for b in e.backends_for("web", "any", "q")[0]]
        self.assertEqual(names, ["duckduckgo", "brave", "tavily", "searxng"])
        names = [b.name for b in e.backends_for("news", "any", "q")[0]]
        self.assertIn("brave-news", names)


BLOCKED = (200, HTML, fixture_bytes("ddg_blocked.html"))


class BingWebTests(unittest.TestCase):
    def test_parse_decodes_click_links_and_dates(self):
        results = parse_bing_results(fixture_text("bing_web.html"), now=NOW)
        self.assertEqual([r.url for r in results], [
            "https://www.mozilla.org/en-US/firefox/releases/",
            "https://en.wikipedia.org/wiki/Firefox_version_history",
            "https://example.org/plain?x=1&y=2",
        ])  # ad skipped, javascript: dropped, bing.com/ck/a unwrapped
        self.assertEqual(results[0].date, NOW - timedelta(days=2))
        self.assertTrue(results[0].snippet.startswith("Firefox 142 was released"))
        self.assertEqual(results[1].date.date().isoformat(), "2026-07-10")
        self.assertIsNone(results[2].date)
        self.assertEqual([r.rank for r in results], [1, 2, 3])
        self.assertEqual({r.backend for r in results}, {"bing-web"})

    def test_target_decoding(self):
        self.assertIsNone(bing_web_target("https://www.bing.com/ck/a?u=a1bm90LWEtdXJs"))  # decodes to "not-a-url"
        self.assertIsNone(bing_web_target("https://www.bing.com/ck/a?u=zzz"))
        self.assertIsNone(bing_web_target("javascript:alert(1)"))
        # a host that only ends in "bing.com" is not Bing (review 19)
        self.assertEqual(bing_web_target("https://www.dubbing.com/page"), "https://www.dubbing.com/page")

    def test_a_hostile_relative_date_does_not_break_the_page(self):
        # "5000000 days ago" overflowed the date and dropped every result of the page (review 19)
        from fresh_web.search.bing import _split_date
        now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.assertEqual(_split_date("5000000 days ago · hello", now), ("5000000 days ago · hello", None))
        self.assertEqual(_split_date("2 days ago · hello", now)[1].date().isoformat(), "2026-12-02")
        # an age of years is the snippet's own text, never Bing's date (no planted 1999 date)
        self.assertIsNone(_split_date("9999 days ago · hello", now)[1])
        self.assertIsNone(_split_date("9999 weeks ago · hello", now)[1])
        # a fully qualified host (trailing dot) is still Bing
        self.assertEqual(bing_web_target("https://cn.bing.com./ck/a?u=a1aHR0cHM6Ly9leGFtcGxlLm9yZy8"), "https://example.org/")

    def test_search_sends_market(self):
        fetcher = FakeFetcher({"https://www.bing.com/search": (200, HTML, fixture_bytes("bing_web.html"))})
        results = BingWeb(fetcher, "en-US").search("firefox release", "week", 2)
        self.assertEqual(len(results), 2)
        query = parse_qs(urlsplit(fetcher.calls[0][0]).query)
        self.assertEqual(query["mkt"], ["en-US"])
        self.assertNotIn("filters", query)  # the date filter did nothing; it is not pretended

    def test_off_topic_decoys_are_dropped(self):
        fetcher = FakeFetcher({"https://www.bing.com/search": (200, HTML, fixture_bytes("bing_decoys.html"))})
        results = BingWeb(fetcher).search("fastapi dependency injection", "any", 10)
        self.assertEqual([r.url for r in results], ["https://fastapi.tiangolo.com/tutorial/dependencies/"])
        self.assertEqual(results[0].rank, 1)
        # site: operators are not content terms
        self.assertEqual(len(BingWeb(fetcher).search("fastapi dependency injection site:fastapi.tiangolo.com", "any", 10)), 1)

    def test_all_decoys_means_answered_nothing_not_a_block(self):
        fetcher = FakeFetcher({"https://www.bing.com/search": (200, HTML, fixture_bytes("bing_all_decoys.html"))})
        self.assertEqual(BingWeb(fetcher).search("fastapi dependency injection", "any", 10), [])
        routes = {"https://html.duckduckgo.com/html/": BLOCKED, "https://lite.duckduckgo.com/lite/": BLOCKED,
                  "https://www.bing.com/search": (200, HTML, fixture_bytes("bing_all_decoys.html")),
                  "https://en.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json"))}
        e = SearchEngine(test_config(), FakeFetcher(routes), DiskCache(None, enabled=False))
        out = e.search("fastapi dependency injection", "web")
        self.assertEqual(out.succeeded.get("bing-web"), 0)
        self.assertIsNone(e.health.state("bing-web"))  # no cooldown for an empty answer
        self.assertNotIn("bing-web", {r.backend for r in out.results})

    def test_a_changed_bing_layout_is_an_error_not_an_empty_answer(self):
        # result items that no longer parse (review 19): the markup changed, which must show, as DDG's does
        changed = b'<ol id="b_results"><li class="b_algo"><div class="new-title">Result</div></li></ol>'
        fetcher = FakeFetcher({"https://www.bing.com/search": (200, HTML, changed)})
        with self.assertRaisesRegex(Exception, "layout may have changed"):
            BingWeb(fetcher).search("fastapi dependency injection", "any", 10)
        empty = b'<ol id="b_results"><li class="b_no">No results</li></ol>'
        fetcher = FakeFetcher({"https://www.bing.com/search": (200, HTML, empty)})
        self.assertEqual(BingWeb(fetcher).search("fastapi dependency injection", "any", 10), [])

    def test_bing_is_not_a_native_freshness_source(self):
        self.assertFalse(BingWeb(FakeFetcher()).native_freshness)
        raw = [SearchResult("Old undated page", "https://a.test/x", backend="bing-web", rank=1)]
        out, _ = rank(raw, "week", "web", {"bing-web": BingWeb(FakeFetcher())}, NOW)
        plain = rank(raw, "any", "web", {"bing-web": BingWeb(FakeFetcher())}, NOW)[0]
        self.assertEqual(len(out), 1)  # kept, but undated results are discounted under a freshness window
        self.assertIsNone(out[0].date)
        self.assertTrue(plain)

    def test_captcha_and_denial_are_errors_and_denial_is_a_block(self):
        fetcher = FakeFetcher({"https://www.bing.com/search": (200, HTML, fixture_bytes("bing_captcha.html"))})
        with self.assertRaises(BlockedError):  # a captcha served with HTTP 200 is a block too
            BingWeb(fetcher).search("x", "any", 5)
        fetcher = FakeFetcher({"https://www.bing.com/search": (429, HTML, b"")})
        with self.assertRaises(BlockedError):
            BingWeb(fetcher).search("x", "any", 5)


class CircuitBreakerTests(unittest.TestCase):
    def routes(self, ddg=BLOCKED):
        return {
            "https://html.duckduckgo.com/html/": ddg,
            "https://lite.duckduckgo.com/lite/": ddg,
            "https://www.bing.com/search": (200, HTML, fixture_bytes("bing_web.html")),
            "https://en.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json")),
        }

    def engine(self, routes, cache=None, **cfg):
        fetcher = FakeFetcher(routes)
        return SearchEngine(test_config(**cfg), fetcher, cache or DiskCache(None, enabled=False)), fetcher

    @staticmethod
    def count(fetcher, host):
        return sum(1 for url, _ in fetcher.calls if host in url)

    def test_challenge_cools_ddg_down_and_bing_answers(self):
        e, fetcher = self.engine(self.routes())
        first = e.search("firefox release this week", "web")
        self.assertIn("duckduckgo", first.failed)
        self.assertIn("bing-web", first.succeeded)
        self.assertEqual(first.results[0].backend, "bing-web")  # the second engine leads, not Wikipedia
        self.assertEqual(self.count(fetcher, "duckduckgo.com"), 2)  # html and lite, once
        second = e.search("firefox release notes", "web")
        self.assertEqual(self.count(fetcher, "duckduckgo.com"), 2)  # cooling: no request at all
        self.assertIn("cooling down until", second.failed["duckduckgo"])
        self.assertIn("bing-web", second.succeeded)
        self.assertEqual(e.health.state("duckduckgo")["fails"], 1)

    def test_cooldown_expires_doubles_and_success_clears(self):
        now = [1000.0]
        e, fetcher = self.engine(self.routes())
        e.health = BackendHealth(None, clock=lambda: now[0])
        e.search("q one", "web")
        self.assertEqual(e.health.state("duckduckgo")["until"], 1000.0 + cooldown_for(1))
        now[0] += 601  # rested: asked again, blocked again, twice as long
        e.search("q two", "web")
        self.assertEqual(self.count(fetcher, "duckduckgo.com"), 4)
        self.assertEqual(e.health.state("duckduckgo")["until"], now[0] + cooldown_for(2))
        self.assertEqual(cooldown_for(2), 1200)
        self.assertEqual(cooldown_for(10), 3600)  # capped at an hour
        fetcher.routes["https://html.duckduckgo.com/html/"] = (200, HTML, fixture_bytes("ddg_results.html"))
        now[0] += 1201
        out = e.search("q three", "web")
        self.assertIn("duckduckgo", out.succeeded)
        self.assertIsNone(e.health.state("duckduckgo"))  # cleared by the success

    def test_state_is_shared_through_the_cache_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, _ = self.engine(self.routes(), DiskCache(Path(tmp), True))
            a.search("q one", "web")
            b, fetcher = self.engine(self.routes(), DiskCache(Path(tmp), True))  # another server process
            out = b.search("q two", "web")
            self.assertEqual(self.count(fetcher, "duckduckgo.com"), 0)
            self.assertIn("cooling down", out.failed["duckduckgo"])

    def test_plain_failures_do_not_trigger_the_breaker(self):
        e, fetcher = self.engine(self.routes((503, HTML, b"")))
        e.search("q one", "web")
        e.search("q two", "web")
        self.assertIsNone(e.health.state("duckduckgo"))
        self.assertEqual(self.count(fetcher, "duckduckgo.com"), 4)

    def test_degraded_answer_is_marked_and_cached_only_briefly(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, fetcher = self.engine(self.routes(), DiskCache(Path(tmp), True), cache_enabled=True)
            out = e.search("firefox release this week", "web")
            self.assertIn("duckduckgo", out.degraded)
            self.assertIn("bing-web", out.degraded)
            from fresh_web.tools import format_search
            self.assertIn("Degraded:", format_search(out, now=NOW))
            again = e.search("firefox release this week", "web")
            self.assertTrue(again.cached)  # within the short degraded lifetime
            self.assertTrue(again.degraded)
            bing_calls = self.count(fetcher, "bing.com")
            import fresh_web.search.engine as engine_mod
            real = engine_mod.time.time
            try:
                engine_mod.time.time = lambda: real() + engine_mod.DEGRADED_TTL + 5
                late = e.search("firefox release this week", "web")
            finally:
                engine_mod.time.time = real
            self.assertFalse(late.cached)  # a degraded answer is not served for the normal TTL
            self.assertGreater(self.count(fetcher, "bing.com"), bing_calls)

    def test_healthy_answer_is_not_degraded_and_is_cached(self):
        routes = self.routes((200, HTML, fixture_bytes("ddg_results.html")))
        with tempfile.TemporaryDirectory() as tmp:
            e, _ = self.engine(routes, DiskCache(Path(tmp), True), cache_enabled=True)
            out = e.search("asyncio taskgroup", "web")
            self.assertEqual(out.degraded, "")
            self.assertNotIn("bing-web", out.succeeded)  # the fallback engine is not asked when DDG answers
            self.assertTrue(e.search("asyncio taskgroup", "web").cached)

    def test_cooldown_is_overflow_safe_and_clamped(self):
        self.assertEqual(cooldown_for(1030), 3600)
        self.assertEqual(cooldown_for(10 ** 9), 3600)
        now = [10_000_000.0]
        h = BackendHealth(None, clock=lambda: now[0])
        for _ in range(1100):
            h.record_block("x", "bot challenge")  # never raises
        self.assertLessEqual(h.state("x")["fails"], 11)
        self.assertLessEqual(h.state("x")["until"], now[0] + 3600)
        for bad in (float("inf"), 1e18, float("nan"), now[0] + 10 ** 7):
            h._mem["y"] = {"fails": 3, "until": bad, "reason": "r"}
            cooling = h.cooling("y")
            self.assertTrue(cooling is None or cooling["until"] <= now[0] + 3600, bad)
        h._mem["z"] = {"fails": 10 ** 400 if False else 5, "until": now[0] + 99999, "reason": "clock was set back"}
        self.assertLessEqual(h.cooling("z")["until"], now[0] + 3600)

    def test_old_block_does_not_double_a_new_cooldown(self):
        now = [10_000_000.0]
        h = BackendHealth(None, clock=lambda: now[0])
        h.record_block("x", "bot challenge")
        h.record_block("x", "bot challenge")
        self.assertEqual(h.state("x")["fails"], 2)
        now[0] += 3 * 86400
        h.record_block("x", "bot challenge")
        self.assertEqual(h.state("x")["fails"], 1)
        self.assertEqual(h.state("x")["until"], now[0] + cooldown_for(1))

    def test_doctor_style_state_description(self):
        from fresh_web.search.health import describe
        h = BackendHealth(None, clock=lambda: 5000.0)
        self.assertEqual(describe(h.state("x")), "ok")
        h.record_block("x", "bot challenge")
        text = describe(h.state("x"), now=5001.0)
        self.assertTrue(text.startswith("cooling until ") and " local time (after " in text and "bot challenge" in text)
        self.assertTrue(describe(h.state("x"), now=99999.0).startswith("ok"))


if __name__ == "__main__":
    unittest.main()
