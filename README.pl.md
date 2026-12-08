# fresh-web

**Aktualny dostęp do sieci z cytowaniem źródeł dla Claude Code. Bez kluczy API, bez kont, bez telemetrii, nic do zainstalowania przez `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Strona:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pl/index.html) — wszystkie wtyczki Vobank dla Claude Code w jednym miejscu

fresh-web to wtyczka do Claude Code i serwer [MCP](https://modelcontextprotocol.io) działający przez stdio, napisany wyłącznie w oparciu o bibliotekę standardową Pythona (3.9+). Udostępnia modelowi pięć narzędzi do przeszukiwania sieci na żywo, czytania stron i zwracania dosłownych fragmentów z numerowanymi cytatami i datami.

## Instalacja

### Jako wtyczka Claude Code (zalecane)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Wymaganie: Python 3.9+ w `PATH` (`python3` lub `python`; w Windows działa też program uruchamiający `py`).

### Z klonu, jako zwykły serwer MCP

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

W Windows użyj `C:\path\to\fresh-web\launcher\fresh-web.cmd`. Ustawienia przekazuje się przez `-e`, na przykład `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Inni klienci MCP

Działa każdy klient, który potrafi uruchomić serwer stdio. Konfiguracja ogólna:

```json
{
  "mcpServers": {
    "fresh-web": {
      "command": "/path/to/fresh-web/launcher/fresh-web",
      "env": { "FRESH_WEB_REGION": "auto" }
    }
  }
}
```

Sprawdź, czy wszystko działa (backendy wyszukiwania są pobierane przez scraping i mogą przestać działać):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Narzędzia

| Narzędzie | Co robi |
|---|---|
| `web_search` | Przeszukuje sieć na żywo (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Wyniki mają daty ISO, gdy są znane. |
| `web_read` | Pobiera adres URL i zwraca czysty Markdown z HTML, RSS/Atom, JSON, zwykłego tekstu lub prostych plików PDF, z datami publikacji/modyfikacji. Długie strony są dzielone na części parametrem `start`. |
| `web_research` | Jedno wywołanie: wyszukuje, równolegle czyta najlepsze źródła i zwraca najtrafniejsze **dosłowne** fragmenty z cytatami `[n]` i datami. Źródła nie na temat są pomijane i zastępowane kolejnym wynikiem. Bez streszczeń AI: odpowiedź pisze Claude. |
| `web_verify` | Sprawdza pojedyncze twierdzenie faktograficzne: wyszukuje źródła potwierdzające i zaprzeczające, czyta je i zwraca datowane fragmenty. |
| `package_intel` | Sprawdza zależności projektu (pliki lock Pythona, npm, Rusta, Go): znane podatności z OSV.dev z datowanymi linkami do biuletynów, najnowsza wersja, flagi deprecated / yanked. Wysyła tylko nazwy i wersje pakietów. Zobacz [README.md](docs/guide.md#dependency-check) (po angielsku). |

W wierszu poleceń dostępne są te same `search`, `read`, `research` oraz `doctor`, `clear-cache` i `--version`.

## Bezpieczeństwo: treści niezaufane

Wszystko, co kontroluje strona internetowa lub wyszukiwarka (tekst, tytuł, autor, nazwa witryny, cel przekierowania, tytuły wyników), jest traktowane jako niezaufane:

- jest opakowywane w koperty `<untrusted-web-content>`;
- niewidoczne znaki są usuwane, a adresy URL są wypisywane w kodowaniu procentowym;
- linie wyglądające na prompt injection są oznaczane;
- adresy sieci prywatnych są blokowane, `robots.txt` jest respektowany (RFC 9309), a każde pobranie ma twardy limit czasu.

## Konfiguracja

Wszystko jest opcjonalne i odczytywane ze zmiennych środowiskowych. Liczby spoza zakresu są przycinane do podanego zakresu.

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Twardy limit czasu jednego pobrania (2-120 s, wraz z przekierowaniami). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Maksymalny odczytany (i zdekompresowany) rozmiar treści odpowiedzi na jedno pobranie. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | Liczba obsługiwanych przekierowań (0-20); każdy przeskok jest weryfikowany ponownie. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | Zezwala na adresy localhost / prywatne / link-local. Domyślnie wyłączone. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` lub `ignore`: czy przestrzegać `robots.txt` przy czytaniu stron. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: strony, których treść pokazuje dopiero JavaScript (puste powłoki aplikacji), renderuje lokalny Chrome/Edge w trybie headless; cały jego ruch przechodzi przez filtr adresów. `off` wyłącza. Ścieżka przeglądarki: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Włącza pamięć podręczną na dysku. |
| `FRESH_WEB_CACHE_DIR` | katalog pamięci podręcznej użytkownika | Ścieżka pamięci podręcznej. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Limit rozmiaru pamięci podręcznej (1-100000; stare wpisy są usuwane). |
| `FRESH_WEB_READ_TTL` | `3600` | Jak długo (w sekundach, 0-2592000) przeczytana strona jest serwowana z pamięci podręcznej; 0 wyłącza. |
| `FRESH_WEB_SEARCH_TTL` | `900` | Jak długo (w sekundach, 0-604800) wyniki wyszukiwania są buforowane; dla `freshness=day` maksymalnie 300. |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Minimalny odstęp między rozpoczęciami żądań do tego samego hosta (0-30 s). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | User-Agent wysyłany z żądaniami. |
| `FRESH_WEB_REGION` | `auto` (nieustawione) | Region wyszukiwania i `Accept-Language` (np. `de-DE`). Nieustawione lub `auto`: każde wyszukiwanie w regionie języka zapytania, gdy jest on jednoznaczny, w przeciwnym razie `en-US`; ustawiona wartość obowiązuje dla każdego zapytania. |
| `FRESH_WEB_WIKI_LANG` | część językowa regionu | Wersja językowa Wikipedii (np. `de`). |
| `FRESH_WEB_BACKENDS` | puste (wszystkie) | Lista dozwolonych nazw backendów, rozdzielona przecinkami. |
| `FRESH_WEB_DISABLE_BACKENDS` | puste | Lista zablokowanych nazw backendów (np. `google-news`). |
| `BRAVE_API_KEY` | puste | Dodaje Brave Search jako dodatkowy backend. |
| `TAVILY_API_KEY` | puste | Dodaje Tavily jako dodatkowy backend. |
| `FRESH_WEB_SEARXNG_URL` (lub `SEARXNG_URL`) | puste | Dodaje Twoją instancję SearXNG (może działać pod adresem prywatnym). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Oznacza w wynikach linie przypominające polecenia. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Poziom logowania Pythona; logi trafiają na stderr. |

## Prywatność

fresh-web nie ma telemetrii ani kont. Wysyła żądania tylko w odpowiedzi na wywołania narzędzi: tekst zapytania trafia do wyszukiwarek, a przy czytaniu pobierane są same strony oraz `/robots.txt` każdego źródła. Lokalną pamięć podręczną usuniesz poleceniem `python -m fresh_web clear-cache`.

---

Pełna dokumentacja: [README.md](README.md) (po angielsku).
