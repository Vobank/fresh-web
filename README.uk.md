# fresh-web

**Актуальний доступ до вебу з посиланнями на джерела для Claude Code. Без API-ключів, без облікових записів, без телеметрії, нічого встановлювати через `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Сайт:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/uk/index.html) — усі плагіни Vobank для Claude Code в одному місці

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Що вміє

- Шукає в живому вебі (`web_search`) з фільтрами за новинами, технологіями та свіжістю; результати мають дати ISO.
- Читає будь-який URL як чистий Markdown (`web_read`): HTML, RSS/Atom, JSON, текст, прості PDF.
- Досліджує одним викликом (`web_research`): дослівні уривки з посиланнями `[n]`, без підсумку від ШІ.
- Перевіряє твердження (`web_verify`) і ваші залежності (`package_intel`, OSV.dev).
- Без ключів, без телеметрії, лише стандартна бібліотека Python; вебвміст вважається недовіреним.

## Встановлення

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Потрібен Python 3.9+ у `PATH`. Claude Desktop (одним кліком) та інші клієнти MCP: [інші способи встановлення](docs/guide.md#other-ways-to-install) (англійською).

## Інструменти

| Інструмент | Що робить |
|---|---|
| `web_search` | Шукає в живому вебі за типом і свіжістю, з датами. |
| `web_read` | Завантажує URL і повертає чистий Markdown. |
| `web_research` | Шукає, читає найкращі джерела й повертає цитовані дослівні уривки. |
| `web_verify` | Знаходить докази за твердження й проти нього. |
| `package_intel` | Вразливості та версії ваших залежностей. |

## Документація

- [Повний посібник](docs/guide.md) (англійською): варіанти встановлення, параметри, налаштування, обмеження, усунення несправностей, приватність.
- [Приклади](docs/examples.md) і [налаштування](docs/configuration.md) (англійською)
- [Порівняння](docs/comparison.md) і [якість досліджень](docs/research-quality.md) (англійською)
- [SECURITY.md](SECURITY.md): модель загроз і приватні повідомлення
- [CHANGELOG.md](CHANGELOG.md): історія версій

## Ліцензія

[MIT](LICENSE)
