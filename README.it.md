# fresh-web

**Accesso al web aggiornato e con fonti citate per Claude Code. Nessuna chiave API, nessun account, nessuna telemetria, nulla da installare con `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [**Italiano**](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Sito web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/it/index.html) — tutti i plugin Vobank per Claude Code in un unico posto

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Cosa fa

- Cerca nel web in tempo reale (`web_search`) con filtri per notizie, tecnologia e aggiornamento; i risultati riportano date ISO.
- Legge qualsiasi URL come Markdown pulito (`web_read`): HTML, RSS/Atom, JSON, testo, PDF semplici.
- Fa ricerca in una sola chiamata (`web_research`): passaggi testuali con citazioni `[n]`, senza riassunto dell'IA.
- Verifica un'affermazione (`web_verify`) e le tue dipendenze (`package_intel`, OSV.dev).
- Senza chiavi, senza telemetria, solo libreria standard di Python; i contenuti web sono trattati come non attendibili.

## Installazione

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Richiede Python 3.9+ nel `PATH`. Claude Desktop (con un clic) e altri client MCP: [altri modi per installare](docs/guide.md#other-ways-to-install) (in inglese).

## Strumenti

| Strumento | Cosa fa |
|---|---|
| `web_search` | Cerca nel web in tempo reale per tipo e aggiornamento, con le date. |
| `web_read` | Scarica un URL e restituisce Markdown pulito. |
| `web_research` | Cerca, legge le fonti principali e restituisce passaggi testuali citati. |
| `web_verify` | Trova prove a favore e contro un'affermazione. |
| `package_intel` | Vulnerabilità e versioni delle tue dipendenze. |

## Documentazione

- [Guida completa](docs/guide.md) (in inglese): opzioni di installazione, parametri, configurazione, limiti, risoluzione dei problemi, privacy.
- [Esempi](docs/examples.md) e [configurazione](docs/configuration.md) (in inglese)
- [Confronto](docs/comparison.md) e [qualità della ricerca](docs/research-quality.md) (in inglese)
- [SECURITY.md](SECURITY.md): modello di minaccia e segnalazioni private
- [CHANGELOG.md](CHANGELOG.md): cronologia delle versioni

## Licenza

[MIT](LICENSE)
