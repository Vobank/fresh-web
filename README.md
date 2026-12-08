# fresh-web

**Current, cited web access for Claude Code. No API keys, no accounts, no telemetry, nothing to `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Website:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/en/index.html) — all Vobank plugins for Claude Code in one place

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## What it does

- Searches the live web (`web_search`) with news, tech and freshness filters; results carry ISO dates.
- Reads any URL as clean Markdown (`web_read`): HTML, RSS/Atom, JSON, text, simple PDFs.
- Researches in one call (`web_research`): verbatim passages with `[n]` citations, no AI summary.
- Checks a claim (`web_verify`) and your dependencies (`package_intel`, OSV.dev).
- Keyless, no telemetry, pure Python standard library; web content is treated as untrusted.

## Install

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Needs Python 3.9+ on `PATH`. Claude Desktop (one click) and other MCP clients: [other ways to install](docs/guide.md#other-ways-to-install).

## Tools

| Tool | What it does |
|---|---|
| `web_search` | Search the live web by kind and freshness, with dates. |
| `web_read` | Fetch a URL and return clean Markdown. |
| `web_research` | Search, read the top sources, return cited verbatim passages. |
| `web_verify` | Find evidence for and against one claim. |
| `package_intel` | Vulnerabilities and versions of your dependencies. |

## Documentation

- [Full guide](docs/guide.md): install options, parameters, configuration, limitations, troubleshooting, privacy.
- [Examples](docs/examples.md) and [configuration](docs/configuration.md)
- [How it compares](docs/comparison.md) and [research quality](docs/research-quality.md)
- [SECURITY.md](SECURITY.md): threat model and private reporting
- [CHANGELOG.md](CHANGELOG.md): release history


## License

[MIT](LICENSE)