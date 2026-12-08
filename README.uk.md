# fresh-web

**Актуальний доступ до вебу з посиланнями на джерела для Claude Code. Без API-ключів, без облікових записів, без телеметрії, нічого встановлювати через `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Сайт:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/uk/index.html) — усі плагіни Vobank для Claude Code в одному місці

fresh-web — це плагін для Claude Code і stdio-сервер [MCP](https://modelcontextprotocol.io), написаний лише на стандартній бібліотеці Python (3.9+). Він дає моделі п'ять інструментів для пошуку в живому вебі, читання сторінок і повернення дослівних уривків із нумерованими цитатами та датами.

## Встановлення

### Як плагін Claude Code (рекомендовано)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Вимога: Python 3.9+ у `PATH` (`python3` або `python`; у Windows також працює лаунчер `py`).

### Із клону, як звичайний MCP-сервер

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

У Windows використовуйте `C:\path\to\fresh-web\launcher\fresh-web.cmd`. Налаштування передаються через `-e`, наприклад `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Інші MCP-клієнти

Підійде будь-який клієнт, що вміє запускати stdio-сервер. Загальна конфігурація:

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

Перевірте, що все працює (пошукові бекенди отримують дані скрейпінгом і можуть зламатися):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Інструменти

| Інструмент | Що робить |
|---|---|
| `web_search` | Шукає в живому вебі (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Результати містять дати ISO, якщо вони відомі. |
| `web_read` | Завантажує URL і повертає чистий Markdown із HTML, RSS/Atom, JSON, звичайного тексту чи простих PDF з датами публікації/зміни. Довгі сторінки розбиваються на частини параметром `start`. |
| `web_research` | Один виклик: пошук, паралельне читання найкращих джерел і повернення найрелевантніших **дослівних** уривків із цитатами `[n]` та датами. Джерела не за темою пропускаються й замінюються наступним результатом. Жодного AI-підсумовування: відповідь пише Claude. |
| `web_verify` | Перевіряє одне фактичне твердження: шукає джерела «за» і «проти», читає їх і повертає датовані уривки. |
| `package_intel` | Перевіряє залежності проєкту (lock-файли Python, npm, Rust, Go): відомі вразливості з OSV.dev з датованими посиланнями на бюлетені, остання версія, позначки deprecated / yanked. Надсилає лише назви пакетів і версії. Див. [README.md](docs/guide.md#dependency-check) (англійською). |

У командному рядку доступні ті самі `search`, `read`, `research`, а також `doctor`, `clear-cache` і `--version`.

## Безпека: недовірений вміст

Усе, що контролює вебсторінка чи пошукова система (текст, заголовок, автор, назва сайту, ціль перенаправлення, заголовки результатів), вважається недовіреним:

- воно загортається в конверти `<untrusted-web-content>`;
- невидимі символи вилучаються, а URL виводяться з відсотковим кодуванням;
- рядки, схожі на prompt injection, позначаються;
- адреси приватних мереж блокуються, `robots.txt` дотримується (RFC 9309), а кожне завантаження має жорсткий ліміт часу.

## Конфігурація

Усе необов'язкове й зчитується зі змінних середовища. Числа поза діапазоном обмежуються вказаним діапазоном.

| Змінна | Типово | Значення |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Жорсткий ліміт часу одного завантаження (2-120 с, разом із перенаправленнями). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Максимальний розмір тіла відповіді, що читається (і розпаковується) за одне завантаження. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | Кількість перенаправлень, за якими йде клієнт (0-20); кожен перехід перевіряється повторно. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | Дозволяє адреси localhost / приватні / link-local. Типово вимкнено. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` або `ignore`: чи дотримуватися `robots.txt` під час читання сторінок. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: сторінки, вміст яких з'являється лише після JavaScript (порожні оболонки застосунків), рендерить локальний Chrome/Edge у headless-режимі; увесь його трафік іде через фільтр адрес. `off` вимикає. Шлях до браузера: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Вмикає дисковий кеш. |
| `FRESH_WEB_CACHE_DIR` | каталог кешу користувача | Шлях до кешу. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Обмеження розміру кешу (1-100000; старі записи видаляються). |
| `FRESH_WEB_READ_TTL` | `3600` | Скільки секунд (0-2592000) прочитана сторінка віддається з кешу; 0 вимикає. |
| `FRESH_WEB_SEARCH_TTL` | `900` | Скільки секунд (0-604800) кешуються результати пошуку; для `freshness=day` не більше 300. |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Мінімальний інтервал між початками запитів до того самого хоста (0-30 с). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | User-Agent, що надсилається із запитами. |
| `FRESH_WEB_REGION` | `auto` (не задано) | Регіон пошуку та `Accept-Language` (наприклад, `de-DE`). Не задано або `auto`: кожен пошук іде в регіоні мови запиту, якщо вона зрозуміла, інакше `en-US`; задане значення діє для всіх запитів. |
| `FRESH_WEB_WIKI_LANG` | мовна частина регіону | Мовний розділ Вікіпедії (наприклад, `de`). |
| `FRESH_WEB_BACKENDS` | порожньо (усі) | Список дозволених назв бекендів, через кому. |
| `FRESH_WEB_DISABLE_BACKENDS` | порожньо | Список заборонених назв бекендів (наприклад, `google-news`). |
| `BRAVE_API_KEY` | порожньо | Додає Brave Search як додатковий бекенд. |
| `TAVILY_API_KEY` | порожньо | Додає Tavily як додатковий бекенд. |
| `FRESH_WEB_SEARXNG_URL` (або `SEARXNG_URL`) | порожньо | Додає ваш екземпляр SearXNG (може бути на приватній адресі). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Позначає у виводі рядки, схожі на інструкції. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Рівень логування Python; логи йдуть у stderr. |

## Приватність

У fresh-web немає ні телеметрії, ні облікових записів. Запити надсилаються лише на виконання ваших викликів інструментів: текст запиту йде до пошукових систем, а під час читання завантажуються самі сторінки та `/robots.txt` кожного джерела. Локальний кеш видаляється командою `python -m fresh_web clear-cache`.

---

Повна документація: [README.md](README.md) (англійською).
