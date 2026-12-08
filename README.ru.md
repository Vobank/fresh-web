# fresh-web

**Актуальный интернет с источниками для Claude Code. Без API-ключей, без аккаунтов, без телеметрии, без `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Сайт:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ru/index.html) — все плагины Vobank для Claude Code в одном месте

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Что умеет

- Ищет в живом вебе (`web_search`) с фильтрами новостей, технологий и свежести; у результатов даты в ISO.
- Читает любой URL как чистый Markdown (`web_read`): HTML, RSS/Atom, JSON, текст, простые PDF.
- Исследует одним вызовом (`web_research`): дословные фрагменты с цитатами `[n]`, без ИИ-пересказа.
- Проверяет утверждение (`web_verify`) и зависимости проекта (`package_intel`, OSV.dev).
- Без ключей и телеметрии, на чистой стандартной библиотеке Python; веб-контент считается недоверенным.

## Установка

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Нужен Python 3.9+ в `PATH`. Другие MCP-клиенты и способы установки: [другие способы](docs/guide.ru.md#другие-способы-установки).

## Инструменты

| Инструмент | Что делает |
|---|---|
| `web_search` | Поиск по живому вебу по типу и свежести, с датами. |
| `web_read` | Загружает URL и возвращает чистый Markdown. |
| `web_research` | Ищет, читает лучшие источники, возвращает дословные фрагменты с цитатами. |
| `web_verify` | Ищет доказательства «за» и «против» одного утверждения. |
| `package_intel` | Уязвимости и версии зависимостей проекта. |

## Документация

- [Полное руководство](docs/guide.ru.md): способы установки, параметры, настройка, ограничения, решение проблем, приватность.
- [Примеры](docs/examples.ru.md) и [настройка](docs/configuration.ru.md)
- [Сравнение с аналогами](docs/comparison.ru.md) и [качество исследования](docs/research-quality.md)
- [SECURITY.md](SECURITY.md): модель угроз и приватные отчёты
- [CHANGELOG.md](CHANGELOG.md): история изменений


## Лицензия

[MIT](LICENSE)