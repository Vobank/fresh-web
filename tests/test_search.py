import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from fresh_web.cache import DiskCache
from fresh_web.fetcher import FetchError
from fresh_web.search.base import Backend, BackendError, SearchResult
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


if __name__ == "__main__":
    unittest.main()
