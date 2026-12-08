# fresh-web

**Aktualny dostęp do sieci z cytowaniem źródeł dla Claude Code. Bez kluczy API, bez kont, bez telemetrii, nic do zainstalowania przez `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Strona:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pl/index.html) — wszystkie wtyczki Vobank dla Claude Code w jednym miejscu

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Co robi

- Przeszukuje żywy internet (`web_search`) z filtrami wiadomości, technologii i świeżości; wyniki mają daty w formacie ISO.
- Czyta dowolny adres URL jako czysty Markdown (`web_read`): HTML, RSS/Atom, JSON, tekst, proste pliki PDF.
- Prowadzi research jednym wywołaniem (`web_research`): dosłowne fragmenty z cytowaniami `[n]`, bez streszczenia AI.
- Sprawdza twierdzenie (`web_verify`) i Twoje zależności (`package_intel`, OSV.dev).
- Bez kluczy, bez telemetrii, czysta biblioteka standardowa Pythona; treści z internetu są traktowane jako niezaufane.

## Instalacja

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Wymaga Pythona 3.9+ w `PATH`. Claude Desktop (jednym kliknięciem) i inni klienci MCP: [inne sposoby instalacji](docs/guide.md#other-ways-to-install) (po angielsku).

## Narzędzia

| Narzędzie | Co robi |
|---|---|
| `web_search` | Przeszukuje żywy internet według rodzaju i świeżości, z datami. |
| `web_read` | Pobiera adres URL i zwraca czysty Markdown. |
| `web_research` | Wyszukuje, czyta najlepsze źródła i zwraca cytowane dosłowne fragmenty. |
| `web_verify` | Znajduje dowody za twierdzeniem i przeciw niemu. |
| `package_intel` | Podatności i wersje Twoich zależności. |

## Dokumentacja

- [Pełny przewodnik](docs/guide.md) (po angielsku): opcje instalacji, parametry, konfiguracja, ograniczenia, rozwiązywanie problemów, prywatność.
- [Przykłady](docs/examples.md) i [konfiguracja](docs/configuration.md) (po angielsku)
- [Porównanie](docs/comparison.md) i [jakość researchu](docs/research-quality.md) (po angielsku)
- [SECURITY.md](SECURITY.md): model zagrożeń i prywatne zgłoszenia
- [CHANGELOG.md](CHANGELOG.md): historia wydań

## Licencja

[MIT](LICENSE)
