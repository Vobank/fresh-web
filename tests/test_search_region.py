"""Per-query search region: the language detector (search/locale.py) and how its region reaches the engines."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from fresh_web.cache import DiskCache
from fresh_web.config import Config
from fresh_web.fetcher import Response
from fresh_web.search.base import PartialResults
from fresh_web.search.ddg import DuckDuckGo, ddg_region
from fresh_web.search.engine import SearchEngine
from fresh_web.search.health import BackendHealth, cooldown_for
from fresh_web.search.locale import query_language, query_regions

from .helpers import FakeFetcher, fixture_bytes, test_config

HTML = {"Content-Type": "text/html; charset=utf-8"}
XML = {"Content-Type": "application/rss+xml"}
JSON = {"Content-Type": "application/json"}
MIXED = "Какая последняя версия Python"


class DetectorTests(unittest.TestCase):
    def test_each_language(self):
        cases = {
            "закон о персональных данных": "ru",
            "Що таке Конституція України": "uk",  # ї
            "Хто такий Шевченко": "uk",  # no і ї є ґ: the word "хто"
            "Какво е България": "bg",
            "東京の人口": "ja",  # kana
            "東京 天気": "ja",  # kanji only, but 気 is the Japanese form
            "서울 인구": "ko",
            "北京的人口是多少": "zh",  # Chinese function characters
            "台灣 天氣": "zh-tw",  # Traditional-only forms
            "ما هي عاصمة مصر": "ar",
            "מה בירת ישראל": "he",
            "Πρωτεύουσα της Ελλάδας": "el",
            "เมืองหลวงของประเทศไทย": "th",
            "Wie hoch ist die Mehrwertsteuer in Deutschland": "de",
            "Quelle est la capitale de la France": "fr",
            "¿Cuál es la capital de Australia?": "es",
            "Qual é a população do Brasil": "pt",
            "Qual è la capitale della Francia": "it",
            "Ile mieszkańców ma Wrocław?": "pl",
            "Türkiye nüfusu kaç": "tr",  # one Turkish word plus Turkish letters
            "Dolar kaç TL": "tr",
            "Por que o céu é azul": "pt",  # "por" and "que" are shared with Spanish; "é" is Portuguese
            "Por que o dólar subiu hoje": "pt",
            "Рецепт борщу з пампушками": "uk",  # "з"
            "红烧肉怎么做": "zh",  # Simplified-only forms
            "怎麼申請護照": "zh-tw",  # 怎 is written in both; 麼 is Traditional
        }
        for query, lang in cases.items():
            self.assertEqual(query_language(query), (lang, False), query)

    def test_mixed_queries_name_something_in_latin_letters(self):
        for query, lang in {
            MIXED: "ru",
            "Як встановити Node.js на Windows": "uk",
            "Windows 11 не загружается после обновления": "ru",
            # Mostly Latin letters, but with words only a speaker of the other language writes.
            "Как настроить nginx reverse proxy": "ru",
            '"asyncio.TaskGroup" как использовать': "ru",
            "React useEffect 使い方": "ja",
            "iPhone 16の値段": "ja",
            "ChatGPT 是什么": "zh",
            "Vue3 和 React 哪个好": "zh",
        }.items():
            self.assertEqual(query_language(query), (lang, True), query)

    def test_operators_and_short_latin_tokens_are_not_names(self):
        for query in ["site:example.com как настроить сервер", "Как установить пакет https://pypi.org/x",
                      "Курс ЦБ к EU", "Витамин D и B12"]:
            lang, mixed = query_language(query)
            self.assertEqual(lang, "ru", query)
            self.assertFalse(mixed, query)

    def test_unsure_keeps_the_default(self):
        for query in [
            "Bundesverfassungsgericht Urteil",  # German word, but no function word: not certain
            "python asyncio taskgroup",
            "La Liga results",
            "Who composed Für Elise",
            "How to say привет in Russian",  # one foreign word in an English sentence
            # English sentences with a name in another script: the English frame wins.
            "What does 東京 mean", "Who is 宮崎駿", "Who is Зеленский", "αβγ filter",
            # English queries about a foreign phrase.
            "Je ne sais quoi meaning", "Ich bin ein Berliner speech", "Por qué no los dos meme",
            "Müller Thomas Bayern München über",  # one German function word among names
            "東京", "日本", "宮崎駿",  # Chinese and Japanese write these alike
            "Python asyncio пример кода",  # no clear majority and no Russian function word
            "Ошибка npm ERR code ERESOLVE",
            # Latin-script ties between languages that share the words.
            "que hora es en madrid", "que es la inflacion", "que tiempo hace en sevilla", "que son los NFT",
            "Por que a Terra gira",
            "Rezept für Kartoffelsalat",  # one function word: too little for a short keyword query
            "Београд ђак",  # Serbian letters: no region for it here
            "Колькі ўсяго",  # Belarusian ў
            "Беларусь Мінск",  # і without anything else Ukrainian
            "Колькі гэта каштуе",  # Belarusian words
            "تهران جمعیت",  # Persian letters
            "नई दिल्ली जनसंख्या",  # Hindi: DuckDuckGo has no Hindi region
            "π approximation",
            "що что",  # as much Ukrainian as Russian evidence
        ]:
            self.assertEqual(query_language(query), (None, False), query)
            self.assertEqual(query_regions(query, "en-US"), ("en-US",), query)

    def test_english_queries_and_foreign_phrases_do_not_switch(self):
        english = [
            "Who composed Für Elise", "La Liga results", "Los Angeles weather", "El Niño forecast", "De Niro movies",
            "Que sera sera lyrics", "Des Moines hotels", "Le Mans 24 hours", "Die Hard sequel", "Das Boot film",
            "Art Nouveau architecture", "Deja vu meaning", "Cafe con leche recipe", "Pizza con funghi",
            "Volkswagen Golf price", "Bon appetit magazine", "Cinco de Mayo history", "Dia de los Muertos",
            "Feliz Navidad song", "São Paulo population", "Rio de Janeiro carnival", "Hasta la vista baby",
            "Mamma Mia musical", "Coup d'etat definition", "Je ne sais quoi meaning", "Ich bin ein Berliner speech",
            "Por qué no los dos meme", "Müller Thomas Bayern München über", "Who is Зеленский", "What does 東京 mean",
        ]
        self.assertEqual(len(english), 30)
        self.assertEqual([q for q in english if query_language(q)[0]], [])
        # An English query with a Japanese or Korean name in its own script: a name is not grammar.
        names = [
            "How to say thank you in Japanese ありがとう", "Uniqlo ユニクロ store hours NYC", "Pokemon ポケモン cards price",
            "Studio Ghibli ジブリ museum tickets", "Sony ソニー earnings", "BTS 방탄소년단 new album",
            "Samsung 삼성 stock price", "Squid Game 오징어 게임 season 3", "Naruto ナルト manga", "Toyota トヨタ recall",
            "Hello Kitty ハローキティ shop", "Kpop 케이팝 concert tickets", "Hyundai 현대 car price",
            "Blackpink 블랙핑크 tour dates", "Yoasobi 夜に駆ける chords", "Kimi no Na wa 君の名は streaming",
        ]
        self.assertEqual([q for q in names if query_language(q)[0]], [])
        # ... while grammar does decide: particles, okurigana, endings, question words.
        for query, lang in {"Python 3.14 の新機能": "ja", "Docker 설치 방법": "ko", "React 어떻게 배우나요": "ko"}.items():
            self.assertEqual(query_language(query), (lang, True), query)

    def test_empty_and_symbols(self):
        for query in ["", "   ", "2024", "?!", "€ 100", "​"]:
            self.assertEqual(query_language(query), (None, False), repr(query))
            self.assertEqual(query_regions(query, "en-US"), ("en-US",))

    def test_very_long_input_is_linear(self):
        for unit, expected in [("закон о данных Python ", ("ru", True)), ("wie ist der Preis ", ("de", False)),
                               ("abc ", (None, False)), ("東京の人口 ", ("ja", False))]:
            text = unit * (200_000 // len(unit))
            started = time.perf_counter()
            self.assertEqual(query_language(text), expected)
            self.assertLess(time.perf_counter() - started, 5.0)  # ~0.1 s; quadratic work would take minutes
        # Long runs without spaces (an operator or address check that backtracks would be quadratic).
        for text in ["a" * 100_000, "site:" * 20_000, "https://" + "x" * 100_000, "Как " + "Ab" * 50_000,
                     "www." * 25_000 + " как"]:
            started = time.perf_counter()
            query_language(text)
            self.assertLess(time.perf_counter() - started, 5.0, text[:20])

    def test_regions(self):
        self.assertEqual(query_regions("закон о персональных данных", "en-US"), ("ru-RU",))
        self.assertEqual(query_regions(MIXED, "en-US"), ("ru-RU", "en-US"))
        self.assertEqual(query_regions("python asyncio", "en-US"), ("en-US",))
        self.assertEqual(query_regions("Qual é a população do Brasil", "en-US"), ("pt-BR",))
        self.assertEqual(query_regions("東京 天気", "en-US"), ("ja-JP",))
        # A Latin-script language gets one region, even when the question names something.
        self.assertEqual(query_regions("Wie installiere ich Python unter Windows", "en-US"), ("de-DE",))

    def test_ddg_region_codes(self):
        for region, kl in {"en-US": "us-en", "de-DE": "de-de", "ru-RU": "ru-ru", "uk-UA": "ua-uk", "pt-BR": "br-pt",
                           "ja-JP": "jp-jp", "ko-KR": "kr-kr", "zh-CN": "cn-zh", "zh-TW": "tw-tzh", "en-GB": "uk-en",
                           "ar-SA": "xa-ar", "el-GR": "gr-el", "he-IL": "il-he", "es-US": "ue-es", "ca-ES": "ct-ca",
                           "es-419": "xl-es", "zh-SG": "wt-wt", "en": "wt-wt"}.items():
            self.assertEqual(ddg_region(region), kl, region)


def ddg_page(*urls):
    items = "".join(f'<div class="result"><a class="result__a" href="{u}">Title {i}</a>'
                    f'<a class="result__snippet">snippet {i}</a></div>' for i, u in enumerate(urls))
    return f"<html><body>{items}</body></html>".encode()


def form_of(call):
    return {k: v[0] for k, v in parse_qs(call[1]["data"].decode()).items()}


BLOCKED_PAGE = fixture_bytes("ddg_blocked.html")


class RegionPlumbingTests(unittest.TestCase):
    def ddg_route(self, pages):
        """A DuckDuckGo endpoint answering per kl value: bytes (a page), an int (that status) or "blocked"."""
        def route(url, **kwargs):
            answer = pages.get(parse_qs(kwargs["data"].decode())["kl"][0], 503)
            if answer == "blocked":
                return Response(url, url, 200, {"content-type": "text/html"}, BLOCKED_PAGE)
            if isinstance(answer, int):
                return Response(url, url, answer, {}, b"")
            return Response(url, url, 200, {"content-type": "text/html"}, answer)
        return route

    def routes(self, pages):
        route = self.ddg_route(pages)
        return {"https://html.duckduckgo.com/html/": route, "https://lite.duckduckgo.com/lite/": route,
                "https://www.bing.com/search": (200, HTML, fixture_bytes("bing_web.html")),
                "https://ru.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json")),
                "https://en.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json"))}

    def engine(self, routes, cache=None, **cfg):
        fetcher = FakeFetcher(routes)
        return SearchEngine(test_config(**cfg), fetcher, cache or DiskCache(None, enabled=False)), fetcher

    @staticmethod
    def ddg_calls(fetcher):
        """(endpoint, kl) of every DuckDuckGo request, in order."""
        return [("lite" if "lite." in u else "html", form_of((u, kw))["kl"]) for u, kw in fetcher.calls
                if "duckduckgo.com" in u]

    def test_query_language_picks_the_region(self):
        e, fetcher = self.engine(self.routes({"ru-ru": ddg_page("https://a.ru/")}))
        out = e.search("закон о персональных данных", "web")
        self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru")])  # one request, Russian region
        self.assertEqual(out.results[0].url, "https://a.ru/")

    def test_english_queries_keep_the_default_region(self):
        for query in ["python asyncio taskgroup", "Who is 宮崎駿", "Je ne sais quoi meaning"]:
            e, fetcher = self.engine(self.routes({"us-en": ddg_page("https://a.test/")}))
            e.search(query, "web")
            self.assertEqual(self.ddg_calls(fetcher), [("html", "us-en")], query)

    def test_mixed_query_also_asks_the_default_region_and_merges(self):
        pages = {"ru-ru": ddg_page("https://habr.test/python", "https://www.python.org/downloads/"),
                 "us-en": ddg_page("https://www.python.org/downloads/", "https://docs.python.org/3/whatsnew/")}
        e, fetcher = self.engine(self.routes(pages))
        out = e.search(MIXED, "web")
        self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru"), ("html", "us-en")])  # one after another
        self.assertEqual([r.url for r in out.results][:3], [
            "https://habr.test/python",  # the query's own region leads
            "https://www.python.org/downloads/",  # listed once
            "https://docs.python.org/3/whatsnew/",  # the English documentation is kept
        ])
        self.assertEqual(out.succeeded, {"duckduckgo": 3})
        self.assertEqual(out.failed, {})
        second_timeout = [kw["timeout"] for u, kw in fetcher.calls if "duckduckgo" in u][1]
        self.assertLessEqual(second_timeout, DuckDuckGo.region_budget)  # within the time left

    def test_a_failing_second_region_costs_no_lite_request_and_is_cached_briefly(self):
        pages = {"ru-ru": ddg_page("https://habr.test/python")}  # us-en answers 503
        with tempfile.TemporaryDirectory() as tmp:
            e, fetcher = self.engine(self.routes(pages), DiskCache(Path(tmp), True))
            out = e.search(MIXED, "web")
            self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru"), ("html", "us-en")])  # no lite for us-en
            self.assertEqual(out.results[0].url, "https://habr.test/python")
            self.assertEqual(out.failed["duckduckgo"], "the en-US query failed: HTTP 503; results are incomplete")
            self.assertFalse(out.degraded)
            self.assertIsNone(e.health.state("duckduckgo"))  # a 503 is not a block
            again = e.search(MIXED, "web")  # a repeat at once: from the cache, no request
            self.assertTrue(again.cached)
            self.assertEqual(len(self.ddg_calls(fetcher)), 2)
            with mock.patch("fresh_web.search.engine.DEGRADED_TTL", -1.0):
                self.assertFalse(e.search(MIXED, "web").cached)  # only briefly: later it asks again
            self.assertEqual(len(self.ddg_calls(fetcher)), 4)

    def test_a_block_in_the_second_region_rests_duckduckgo(self):
        pages = {"ru-ru": ddg_page("https://habr.test/python"), "us-en": "blocked"}
        with tempfile.TemporaryDirectory() as tmp:
            e, fetcher = self.engine(self.routes(pages), DiskCache(Path(tmp), True))
            out = e.search(MIXED, "web")
            self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru"), ("html", "us-en")])
            self.assertEqual(out.results[0].url, "https://habr.test/python")
            self.assertIn("the en-US query failed: bot challenge", out.failed["duckduckgo"])
            self.assertEqual(e.health.state("duckduckgo")["fails"], 1)  # the circuit breaker saw the block
            self.assertTrue(e.search(MIXED, "web").cached)  # the same question again: no request
            later = e.search("Какая последняя версия Node.js", "web")  # another one: DuckDuckGo rests
            self.assertEqual(len(self.ddg_calls(fetcher)), 2)
            self.assertIn("cooling down until", later.failed["duckduckgo"])

    def test_no_second_region_while_duckduckgo_was_blocked_recently(self):
        now = [1000.0]
        e, fetcher = self.engine(self.routes({"ru-ru": ddg_page("https://habr.test/python")}))
        e.health = BackendHealth(None, clock=lambda: now[0])
        e.health.record_block("duckduckgo", "bot challenge")
        now[0] += cooldown_for(1) + 1  # rested: asked again, but with one request only
        out = e.search(MIXED, "web")
        self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru")])
        self.assertIn("not asked (DuckDuckGo was blocked recently)", out.failed["duckduckgo"])
        self.assertIsNone(e.health.state("duckduckgo"))  # ... and the success clears the state
        e.search("Какая последняя версия Node.js", "web")
        self.assertEqual(self.ddg_calls(fetcher)[1:], [("html", "ru-ru"), ("html", "us-en")])

    def test_no_second_region_without_enough_time(self):
        fetcher = FakeFetcher(self.routes({"ru-ru": ddg_page("https://a.ru/"), "us-en": ddg_page("https://a.test/")}))
        ddg = DuckDuckGo(fetcher, "ru-RU", "en-US")
        ddg.region_budget = 1.0  # less than min_extra_time is left after the first request
        out = ddg.search(MIXED, "any", 5)
        self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru")])
        self.assertIsInstance(out, PartialResults)
        self.assertTrue(out.cache_short)
        self.assertIn("not asked (out of time)", out.note)

    def test_a_block_in_the_first_region_is_not_repeated_in_the_second(self):
        e, fetcher = self.engine(self.routes({"ru-ru": "blocked", "us-en": ddg_page("https://a.test/")}))
        out = e.search(MIXED, "web")
        self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru"), ("lite", "ru-ru")])  # us-en is not asked
        self.assertEqual(out.failed["duckduckgo"], "bot challenge")
        self.assertEqual(e.health.state("duckduckgo")["fails"], 1)

    def test_extra_region_uses_the_endpoint_that_answered(self):
        def route(url, **kwargs):  # the html endpoint serves a challenge, lite answers
            if "html." in url:
                return Response(url, url, 200, {"content-type": "text/html"}, BLOCKED_PAGE)
            return Response(url, url, 200, {"content-type": "text/html"}, fixture_bytes("ddg_lite.html"))
        e, fetcher = self.engine({"https://html.duckduckgo.com/html/": route, "https://lite.duckduckgo.com/lite/": route})
        out = e.search(MIXED, "web")
        self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru"), ("lite", "ru-ru"), ("lite", "us-en")])
        self.assertIn("duckduckgo", out.succeeded)
        self.assertIsNone(e.health.state("duckduckgo"))  # lite kept serving: nothing rests

    def test_concurrent_blocks_are_all_counted(self):
        import threading
        health = BackendHealth(None)
        threads = [threading.Thread(target=health.record_block, args=("duckduckgo", "bot challenge")) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(health.state("duckduckgo")["fails"], 8)

    def test_configured_region_is_used_as_it_is(self):
        for region, kl in [("en-US", "us-en"), ("de-DE", "de-de")]:
            e, fetcher = self.engine(self.routes({kl: ddg_page("https://a.test/")}), region=region, region_auto=False)
            e.search(MIXED, "web")
            self.assertEqual(self.ddg_calls(fetcher), [("html", kl)])

    def test_bing_fallback_uses_the_query_region(self):
        e, fetcher = self.engine(self.routes({}))  # DuckDuckGo answers 503 everywhere
        e.search("закон о персональных данных", "web")
        bing = [parse_qs(urlsplit(u).query) for u, _ in fetcher.calls if u.startswith("https://www.bing.com/search")]
        self.assertEqual(len(bing), 1)
        self.assertEqual((bing[0]["mkt"], bing[0]["setlang"], bing[0]["cc"]), (["ru-RU"], ["ru-RU"], ["RU"]))

    def test_news_uses_the_query_region(self):
        routes = {"https://www.bing.com/news/search": (200, XML, fixture_bytes("bing_news.rss")),
                  "https://news.google.com/rss/search": (200, XML, fixture_bytes("google_news.rss"))}
        for query, google_part, mkt in [("東京 天気", "hl=ja-JP&gl=JP&ceid=JP:ja", "ja-JP"),
                                        ("北京的人口是多少", "hl=zh-CN&gl=CN&ceid=CN:zh-Hans", "zh-CN"),
                                        ("台灣 天氣", "hl=zh-TW&gl=TW&ceid=TW:zh-Hant", "zh-TW")]:
            e, fetcher = self.engine(routes)
            e.search(query, "news")
            self.assertIn(google_part, next(u for u, _ in fetcher.calls if "news.google.com" in u))
            bing = next(u for u, _ in fetcher.calls if "bing.com/news" in u)
            self.assertEqual(parse_qs(urlsplit(bing).query)["mkt"], [mkt])

    def test_domain_scope_asks_one_region_only(self):
        pages = {"ru-ru": ddg_page("https://docs.python.org/3/x"), "us-en": ddg_page("https://docs.python.org/3/y")}
        e, fetcher = self.engine(self.routes(pages))
        e.search(MIXED, "web", include_domains=["python.org"])
        self.assertEqual(self.ddg_calls(fetcher), [("html", "ru-ru")])
        self.assertIn("site:python.org", form_of(fetcher.calls[0])["q"])

    def test_cache_key_includes_the_effective_region(self):
        routes = self.routes({"ru-ru": ddg_page("https://a.ru/"), "us-en": ddg_page("https://a.test/")})
        query = "закон о персональных данных"
        with tempfile.TemporaryDirectory() as tmp:
            auto, _ = self.engine(routes, DiskCache(Path(tmp), True))
            self.assertEqual(auto.search(query, "web").results[0].url, "https://a.ru/")
            fixed, _ = self.engine(routes, DiskCache(Path(tmp), True), region_auto=False)
            out = fixed.search(query, "web")  # same query, other region: not the cached Russian answer
            self.assertFalse(out.cached)
            self.assertEqual(out.results[0].url, "https://a.test/")
            again, fetcher = self.engine(routes, DiskCache(Path(tmp), True))
            self.assertTrue(again.search(query, "web").cached)
            self.assertEqual(fetcher.calls, [])


class NoRegionAndEditionTests(unittest.TestCase):
    def test_google_news_editions(self):
        from fresh_web.search.news import google_edition
        self.assertEqual(google_edition("pt", "BR"), ("pt-BR", "BR", "BR:pt-419"))
        self.assertEqual(google_edition("pt", "PT"), ("pt-PT", "PT", "PT:pt-150"))
        self.assertEqual(google_edition("es", "MX"), ("es-419", "MX", "MX:es-419"))
        self.assertEqual(google_edition("es", "419"), ("es-419", "MX", "MX:es-419"))
        self.assertEqual(google_edition("es", "ES"), ("es-ES", "ES", "ES:es"))
        self.assertEqual(google_edition("zh", "TW"), ("zh-TW", "TW", "TW:zh-Hant"))
        self.assertEqual(google_edition("de", "DE"), ("de-DE", "DE", "DE:de"))
        routes = {"https://news.google.com/rss/search": (200, XML, fixture_bytes("google_news.rss")),
                  "https://www.bing.com/news/search": (200, XML, fixture_bytes("bing_news.rss"))}
        fetcher = FakeFetcher(routes)
        e = SearchEngine(test_config(), fetcher, DiskCache(None, enabled=False))
        e.search("Qual é a população do Brasil", "news")
        self.assertIn("hl=pt-BR&gl=BR&ceid=BR:pt-419", next(u for u, _ in fetcher.calls if "news.google.com" in u))

    def test_wt_wt_is_no_region_for_ddg_only(self):
        c = Config.from_env({"FRESH_WEB_REGION": "wt-wt"})
        self.assertEqual((c.region, c.region_auto, c.language_region, c.wiki_lang), ("wt-wt", False, "en-US", "en"))
        routes = {"https://html.duckduckgo.com/html/": (503, HTML, b""), "https://lite.duckduckgo.com/lite/": (503, HTML, b""),
                  "https://www.bing.com/search": (200, HTML, fixture_bytes("bing_web.html")),
                  "https://en.wikipedia.org/w/api.php": (200, JSON, fixture_bytes("wikipedia_search.json"))}
        fetcher = FakeFetcher(routes)
        SearchEngine(test_config(region="wt-wt", region_auto=False), fetcher, DiskCache(None, enabled=False)).search(
            "закон о персональных данных", "web")
        self.assertEqual({form_of(c)["kl"] for c in fetcher.calls if "duckduckgo" in c[0]}, {"wt-wt"})
        bing = next(u for u, _ in fetcher.calls if u.startswith("https://www.bing.com/search"))
        self.assertEqual(set(parse_qs(urlsplit(bing).query)), {"q"})  # no market at all
        from fresh_web.fetcher import _accept_language
        self.assertEqual(_accept_language(c.language_region), "en-US,en;q=0.9")  # not "wt-wt"


class ConfigTests(unittest.TestCase):
    def test_region_values_are_normalised(self):
        for raw, region, auto in [("de_DE", "de-DE", False), ("zh-Hant-TW", "zh-TW", False), ("es-419", "es-419", False),
                                  ("pt-br", "pt-BR", False), ("de", "de-DE", False), ("WT-WT", "wt-wt", False)]:
            c = Config.from_env({"FRESH_WEB_REGION": raw})
            self.assertEqual((c.region, c.region_auto, c.region_note), (region, auto, ""), raw)
        for raw in ["xx", "xyz123", "de-DE-?", "--"]:
            c = Config.from_env({"FRESH_WEB_REGION": raw})
            self.assertEqual((c.region, c.region_auto), ("en-US", True), raw)
            self.assertIn("using auto", c.region_note)

    def test_region_auto_only_without_a_configured_region(self):
        for env, region, auto in [({}, "en-US", True), ({"FRESH_WEB_REGION": " "}, "en-US", True),
                                  ({"FRESH_WEB_REGION": "auto"}, "en-US", True), ({"FRESH_WEB_REGION": "AUTO"}, "en-US", True),
                                  ({"FRESH_WEB_REGION": "en-US"}, "en-US", False),
                                  ({"FRESH_WEB_REGION": "ru-RU"}, "ru-RU", False)]:
            c = Config.from_env(env)
            self.assertEqual((c.region, c.region_auto), (region, auto), env)
        self.assertEqual(Config.from_env({"FRESH_WEB_REGION": "auto"}).wiki_lang, "en")


if __name__ == "__main__":
    unittest.main()
