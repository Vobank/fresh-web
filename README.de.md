# fresh-web

**Aktueller Webzugriff mit Quellenangaben für Claude Code. Keine API-Schlüssel, keine Konten, keine Telemetrie, nichts per `pip install` nachzuinstallieren.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Website:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/de/index.html) — alle Vobank-Plugins für Claude Code an einem Ort

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Was es kann

- Durchsucht das Live-Web (`web_search`) mit Filtern für News, Technik und Aktualität; die Ergebnisse tragen ISO-Daten.
- Liest jede URL als sauberes Markdown (`web_read`): HTML, RSS/Atom, JSON, Text, einfache PDFs.
- Recherchiert in einem Aufruf (`web_research`): wörtliche Passagen mit `[n]`-Quellenangaben, ohne KI-Zusammenfassung.
- Prüft eine Behauptung (`web_verify`) und Ihre Abhängigkeiten (`package_intel`, OSV.dev).
- Ohne Schlüssel, ohne Telemetrie, reine Python-Standardbibliothek; Webinhalte gelten als nicht vertrauenswürdig.

## Installation

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Benötigt Python 3.9+ im `PATH`. Claude Desktop (ein Klick) und andere MCP-Clients: [weitere Installationswege](docs/guide.md#other-ways-to-install) (Englisch).

## Tools

| Tool | Was es tut |
|---|---|
| `web_search` | Durchsucht das Live-Web nach Art und Aktualität, mit Datumsangaben. |
| `web_read` | Ruft eine URL ab und liefert sauberes Markdown. |
| `web_research` | Sucht, liest die besten Quellen und liefert zitierte wörtliche Passagen. |
| `web_verify` | Findet Belege für und gegen eine Behauptung. |
| `package_intel` | Schwachstellen und Versionen Ihrer Abhängigkeiten. |

## Dokumentation

- [Vollständige Anleitung](docs/guide.md) (Englisch): Installationsoptionen, Parameter, Konfiguration, Einschränkungen, Fehlerbehebung, Datenschutz.
- [Beispiele](docs/examples.md) und [Konfiguration](docs/configuration.md) (Englisch)
- [Im Vergleich](docs/comparison.md) und [Recherchequalität](docs/research-quality.md) (Englisch)
- [SECURITY.md](SECURITY.md): Bedrohungsmodell und vertrauliche Meldungen
- [CHANGELOG.md](CHANGELOG.md): Versionsverlauf

## Lizenz

[MIT](LICENSE)
