# fresh-web

**Актуальный интернет с источниками для Claude Code. Без API-ключей, без аккаунтов, без телеметрии, без `pip install`.**

[English](README.md) | [Русский](README.ru.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Türkçe](README.tr.md) | [Polski](README.pl.md) | [Українська](README.uk.md)

fresh-web: плагин Claude Code и stdio-сервер [MCP](https://modelcontextprotocol.io) на чистой стандартной библиотеке
Python (3.9+). Он даёт модели три инструмента:

| Инструмент | Что делает |
|---|---|
| `web_search` | Поиск по живому вебу (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Результаты содержат дату в ISO, если она известна. |
| `web_read` | Загружает URL и возвращает чистый Markdown из HTML, RSS/Atom, JSON, текста или простых PDF с датами публикации и изменения. Длинные страницы листаются параметром `start`. |
| `web_research` | Один вызов: поиск, параллельное чтение лучших источников, самые релевантные **дословные** фрагменты с цитатами `[n]` и датами. Нерелевантные источники пропускаются и заменяются следующими результатами. Без ИИ-пересказа: ответ пишет Claude. |

Всё, что контролирует страница или поисковик (текст, заголовок, автор, название сайта, адрес редиректа, заголовки
и сниппеты результатов, сообщения серверов об ошибках), считается недоверенным: оборачивается в `<untrusted-web-content>`, невидимые символы удаляются, URL
выводятся в percent-кодировке, строки, похожие на prompt injection, помечаются. Адреса частных сетей заблокированы,
`robots.txt` соблюдается (RFC 9309), у каждой загрузки жёсткий дедлайн.

## Установка

### Как плагин Claude Code (рекомендуется)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Нужен Python 3.9+ в `PATH` (`python3` или `python`; в Windows подойдёт и лаунчер `py`).
Плагин запускает сервер через `bin/fresh-web` (`bin/fresh-web.cmd` в Windows). Лаунчер проверяет версию Python,
работает из папки плагина (а не из текущего каталога, поэтому `fresh_web/` или `json.py` в открытом проекте не
подхватятся вместо настоящих модулей) и сам выставляет `PYTHONPATH`.

### Из клона, как обычный MCP-сервер

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/bin/fresh-web
```

В Windows укажите `C:\path\to\fresh-web\bin\fresh-web.cmd`. Настройки передаются через `-e`, например
`claude mcp add fresh-web -e FRESH_WEB_REGION=ru-RU -- /path/to/fresh-web/bin/fresh-web`.

### Другие MCP-клиенты

Подойдёт любой клиент, умеющий запускать stdio-сервер. Общий вид конфигурации:

```json
{
  "mcpServers": {
    "fresh-web": {
      "command": "/path/to/fresh-web/bin/fresh-web",
      "env": { "FRESH_WEB_REGION": "en-US" }
    }
  }
}
```

Если хотите вызывать Python напрямую, пакет должен находиться через `PYTHONPATH`:
`"command": "python3", "args": ["-m", "fresh_web"], "env": {"PYTHONPATH": "/path/to/fresh-web"}`. Запускайте его из
папки fresh-web (например, через `"cwd"`, если клиент это поддерживает): `python -m` сначала импортирует модули из
текущего каталога. Лаунчеры делают это сами.

Проверка (поисковые бэкенды парсятся со страниц и могут ломаться, см. [Ограничения](#ограничения)):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

Команда завершается с кодом 1 и перечисляет проблемы, если у какого-то вида поиска не ответил ни один основной бэкенд,
в том числе когда ответил только запасной (если DuckDuckGo заблокирован, поиск `web` вернёт одни статьи Википедии). Её поиски идут мимо кэша,
поэтому она показывает текущее состояние бэкендов.

## Пример вывода

```text
$ python -X utf8 -m fresh_web search "Python 3.14 release" --kind news --freshness week
Search: "Python 3.14 release" · kind=news · freshness=week · now 2026-11-21T22:03Z
Backends: bing-news 10, google-news 9
<untrusted-web-content id="a89a35bc" source="web search results">
1. Python parallel debugging comes to HPC thanks to TotalView upgrade
   https://www.theregister.com/devops/2026/11/17/python-parallel-debugging-comes-to-hpc-thanks-to-totalview-upgrade/5310564
   2026-11-17T12:14Z (4d ago) · The Register
   At the SC26 supercomputing show this week (booth #2829), Perforce Software is demonstrating how its TotalView ...
...
6. AMD ROCm 10.2 Brings hipFile to PyTorch, LVM, and mdraid Volumes, and Adds 18 Ryzen Processors
   https://news.google.com/rss/articles/CBMilgFBVV95cUxN...
   2026-11-20T16:18Z (1d ago) · StorageReview.com · Google News link (JS redirect, not readable; publisher storagereview.com)
```

```text
$ python -X utf8 -m fresh_web research "What is new in the latest Python release?" --freshness month --max-sources 3
Research: "What is new in the latest Python release?"
Today: 2026-11-21 · freshness=month · searched web: duckduckgo 9; news: bing-news 10, google-news 10
Read 3 of 4 source(s) in 1.9s. Passages are verbatim extracts ranked by lexical relevance (no AI summary): verify, then cite as [n].
<untrusted-web-content id="6e164857" source="web research passages">
[1] Python Release Python 3.15.2 — Python.org · listed 2026-10-25 (27d ago)
https://www.python.org/downloads/release/python-3152/
> # Python 3.15.2
>
> Release date: Oct. 25, 2026
>
> ## This is the second maintenance release of Python 3.15
> ...
</untrusted-web-content id="6e164857">
<untrusted-web-content id="0b2d7c41" source="unread sources and search results">
Could not read:
- https://www.theregister.com/... (robots.txt at https://www.theregister.com disallows automated reading of this URL ...)
More results (not read):
- Python Release Python 3.16.0a2 | Python.org — https://www.python.org/downloads/release/python-3160a2/ · 2026-11-10
</untrusted-web-content id="0b2d7c41">
```

(Сокращено. Результаты зависят от дня и от выдачи поисковиков; вывод инструментов остаётся на английском.)

Те же три инструмента доступны из командной строки: `search`, `read`, `research`, а также `doctor`, `clear-cache`
и `--version`. Без подкоманды `python -m fresh_web` запускает MCP-сервер.

## Параметры инструментов

- `web_search`: `query` (обязательно), `kind` (`web`|`news`|`tech`, по умолчанию `web`), `freshness`
  (`any`|`day`|`week`|`month`|`year`, по умолчанию `any`), `max_results` (1-25, по умолчанию 8).
- `web_read`: `url` (обязательно), `max_chars` (500-100000, по умолчанию 12000), `start` (смещение, по умолчанию 0),
  `links` (`dedupe`|`inline`|`none`, по умолчанию `dedupe`). Смещения считаются по символам самого текста страницы;
  пометки injection добавляются только к части, которую возвращает вызов (и не сдвигают следующие смещения).
- `web_research`: `question` (обязательно), `freshness`, `max_sources` (1-8, по умолчанию 5), `kind`
  (`auto`|`web`|`news`|`tech`, по умолчанию `auto`), `max_chars` (2000-30000, по умолчанию 9000).

Поисковые бэкенды: DuckDuckGo (web, tech), Bing News RSS и Google News RSS (news; `web` со свежестью `day`/`week`
тоже подмешивает Bing News), Hacker News через Algolia (tech), Wikipedia (энциклопедические запросы и как запасной вариант).
Дополнительно, только если вы их настроили: Brave Search API, Tavily API или собственный SearXNG.

## Настройка

Всё необязательно и читается из переменных окружения. Числа вне диапазона приводятся к границам диапазона.

| Переменная | По умолчанию | Диапазон / значения | Назначение |
|---|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | 2-120 секунд | Жёсткий дедлайн одной загрузки (с редиректами); действует, даже если сервер отдаёт данные по байту. |
| `FRESH_WEB_MAX_BYTES` | `5000000` | 50000-50000000 | Максимум читаемого (и распакованного) тела ответа. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | 0-20 | Число переходов по редиректам; каждый проверяется заново. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | `1/true/yes/on`, `0/false/no/off` | Разрешить localhost / частные / link-local адреса. По умолчанию выключено. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` или `ignore` | Соблюдать `robots.txt` при чтении страниц. |
| `FRESH_WEB_CACHE` | `1` | boolean | Включить дисковый кэш. |
| `FRESH_WEB_CACHE_DIR` | каталог кэша пользователя | путь | Windows: `%LOCALAPPDATA%\fresh-web\Cache`; macOS: `~/Library/Caches/fresh-web`; Linux: `$XDG_CACHE_HOME/fresh-web` или `~/.cache/fresh-web`. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | 1-100000 | Предел размера кэша (старое вытесняется). |
| `FRESH_WEB_READ_TTL` | `3600` | 0-2592000 секунд | Сколько прочитанная страница отдаётся из кэша (0 отключает). |
| `FRESH_WEB_SEARCH_TTL` | `900` | 0-604800 секунд | Сколько кэшируется выдача (для `freshness=day` не больше 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | 0-30 секунд | Минимальный интервал между стартами запросов к одному хосту. |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<версия> (+https://github.com/Vobank/fresh-web)` | строка | User-Agent запросов. `robots.txt` всегда сверяется для токена `fresh-web` (его группа, иначе `*`), что бы здесь ни стояло. |
| `FRESH_WEB_REGION` | `en-US` | локаль, например `ru-RU` | Регион поиска и `Accept-Language`. |
| `FRESH_WEB_WIKI_LANG` | языковая часть региона | например `ru` | Языковой раздел Wikipedia для запросов латиницей (вопрос на французском, испанском, португальском, немецком, итальянском, турецком или польском идёт в свой раздел); запросы на другой письменности (кириллица, CJK, арабская, иврит, греческая, деванагари, тайская) идут в раздел этой письменности. |
| `FRESH_WEB_BACKENDS` | пусто (все) | список через запятую | Белый список бэкендов. |
| `FRESH_WEB_DISABLE_BACKENDS` | пусто | список через запятую | Чёрный список бэкендов (например `google-news`). |
| `BRAVE_API_KEY` | пусто | ключ | Добавляет Brave Search как дополнительный бэкенд. |
| `TAVILY_API_KEY` | пусто | ключ | Добавляет Tavily как дополнительный бэкенд. |
| `FRESH_WEB_SEARXNG_URL` (или `SEARXNG_URL`) | пусто | URL | Добавляет ваш SearXNG (может быть в частной сети). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | boolean | Помечать строки, похожие на инструкции для ИИ. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | уровень логов Python | Логи идут в stderr. |

## Сравнение с аналогами

Честно и кратко, только общеизвестные факты. Аналоги меняются, сверяйтесь с их документацией. Столбец fresh-web описывает
то, что делает код этого репозитория.

| | fresh-web | Эталонный сервер `fetch` | Brave Search MCP | Tavily | Exa | Firecrawl | MCP на базе DuckDuckGo |
|---|---|---|---|---|---|---|---|
| Нужен API-ключ | Нет | Нет | Да (ключ Brave API) | Да | Да | Да для облачного API | Нет |
| Веб-поиск | Да (парсинг, без ключа) | Нет (загружает заданный URL) | Да | Да | Да | Да | Да |
| Новости с датами | Да (RSS Bing/Google News) | Нет | Да (эндпоинт новостей) | Да (тема news) | Зависит от плана/эндпоинта | Зависит | Обычно базово |
| Чтение страниц, включая PDF | HTML, ленты, JSON, простые PDF | HTML в Markdown | Только поиск | API извлечения | API содержимого | Да, с рендерингом JS | Часто простая загрузка |
| Исследование с цитатами за один вызов | Да (дословные фрагменты, `[n]`) | Нет | Нет | Поиск с ответами/извлечением | Поиск с содержимым | Отдельные crawl/extract/search | Нет |
| Защита от prompt injection | Конверт (текст и метаданные страницы), удаление невидимого текста, пометка строк | В документации как функция не заявлена | Не заявлена | Не заявлена | Не заявлена | Не заявлена | Не заявлена |
| Блокировка частных IP / SSRF | Да (проверка при единственном resolve) | Эталонный сервер предупреждает о локальном доступе, по умолчанию не блокирует | н/д (облако) | н/д (облако) | н/д (облако) | н/д (облако) | По-разному |
| Рендеринг JavaScript | Нет | Нет | н/д | Облачное извлечение | Облако | Да | Нет |
| Зависимости времени выполнения | Нет (stdlib, Python 3.9+) | Пакет Python/Node | Пакет Node | Облачный сервис | Облачный сервис | Облако или self-host | Зависит от пакета |

Когда лучше другой инструмент: нужны страницы с JavaScript, большой коммерческий индекс или SLA (берите облачный сервис);
нужно лишь загружать известные URL (проще эталонный fetch).

## Ограничения

- **Нет рендеринга JavaScript.** SPA могут вернуться почти пустыми. Попробуйте RSS сайта, документацию или страницу статьи.
- **Поисковые бэкенды парсятся.** HTML DuckDuckGo и страницы Bing/Google News не являются стабильными API: они могут измениться или
  начать блокировать. `python -m fresh_web doctor` покажет, какие бэкенды отвечают; используйте `FRESH_WEB_BACKENDS` /
  `FRESH_WEB_DISABLE_BACKENDS`, либо добавьте ключ Brave/Tavily или SearXNG для надёжности.
- **Ссылки Google News это JS-редиректы**, их нельзя прочитать. Результат помечается и показывает издателя; ищите на его сайте.
- **Релевантность в research лексическая.** `web_research` ранжирует фрагменты по совпадению слов, а не по смыслу, и может включать слабо связанные источники; Claude должен проверять. Китайский, японский и корейский текст сравнивается по парам символов, без словаря.
- **PDF:** извлекаются только простые текстовые PDF; сканы и сложные файлы могут не дать текста (подсказка предлагает HTML-страницу аннотации, если она есть). Текст идёт по дереву страниц; если его не удаётся пройти, текст идёт в порядке файла, и об этом есть примечание.
- Из-за соблюдения `robots.txt` часть новостных сайтов не читается; об этом сообщается в ответе. Сайт, чей `robots.txt` отвечает ошибкой сервера (5xx) или не отвечает за 8 секунд, пропускается на 2 минуты (RFC 9309), и в ошибке сказано, сколько осталось. Если до хоста вообще не достучаться (DNS, соединение, TLS), для самой страницы сообщается эта сетевая ошибка; ничего не запоминается.
- **Патологическая разметка** (сотни тысяч элементов, экстремальная вложенность) рендерится в пределах фиксированного
  бюджета; если он исчерпан, текст обрывается, и об этом есть примечание.
- **Пакеты JSON-RPC (batch)** принимаются только для версий протокола MCP до 2025-06-18, где их убрали.

## Решение проблем

| Симптом | Что делать |
|---|---|
| «every backend failed» / нет результатов | Запустите `python -m fresh_web doctor`. Повторите позже, смените `kind` или добавьте бэкенд. |
| Ошибка `blocked` для URL | Хост указывает на частный/локальный адрес. `FRESH_WEB_ALLOW_PRIVATE=1` ставьте, только если это действительно нужно. |
| Ошибка `robots` | Либо `robots.txt` сайта запрещает автоматическое чтение (выберите другой источник или задайте `FRESH_WEB_ROBOTS=ignore`, если имеете на это право), либо `robots.txt` ответил ошибкой сервера или не ответил вовремя, и по RFC 9309 весь сайт ненадолго считается закрытым: в сообщении сказано, на сколько; повторите позже. |
| Устаревшие ответы | Уменьшите `FRESH_WEB_READ_TTL` / `FRESH_WEB_SEARCH_TTL` или выполните `python -m fresh_web clear-cache`. |
| `Python 3.9+ not found` | Установите Python и убедитесь, что `python3` или `python` есть в `PATH`. |
| Кракозябры в терминале Windows | Используйте `python -X utf8`; сам MCP-сервер всегда работает в UTF-8. |
| Сервер не стартует в клиенте | Выполните `bin/fresh-web --version` в терминале; задайте `FRESH_WEB_LOG_LEVEL=INFO` и смотрите stderr. |

## Приватность

В fresh-web нет телеметрии и аккаунтов. Запросы выполняются только по вашим вызовам инструментов:

- Поиск: `html.duckduckgo.com` и `lite.duckduckgo.com` (web, tech), `www.bing.com` (news), `news.google.com` (news),
  `hn.algolia.com` (tech), `<lang>.wikipedia.org` (энциклопедические запросы и запасной вариант).
- Дополнительно, только при настройке: `api.search.brave.com` (ваш ключ Brave), `api.tavily.com` (ваш ключ Tavily), ваш URL SearXNG.
- Чтение: сами URL страниц и `/robots.txt` каждого читаемого источника.

Текст ваших запросов уходит в перечисленные поисковики. User-Agent по умолчанию называет инструмент и версию.
Локальный кэш (выдача, страницы, robots.txt) хранится в каталоге кэша; `python -m fresh_web clear-cache` удаляет его.

## Разработка

```bash
python -m unittest discover -s tests -t .
```

283 тестов; они используют локальные серверы на `127.0.0.1` и заглушки, без интернета. CI гоняет их на Linux, macOS и Windows
с Python 3.9 и 3.13 и запускает каждый лаунчер с MCP-запросом `initialize`. Модель угроз: [SECURITY.md](SECURITY.md), история изменений: [CHANGELOG.md](CHANGELOG.md).

## Лицензия

[MIT](LICENSE)
