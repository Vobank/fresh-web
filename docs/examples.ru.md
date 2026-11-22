# Пример вывода командной строки

[English](examples.md) | [Русский](examples.ru.md) | [Назад к README](../README.ru.md)

Сырой вывод тех же инструментов из командной строки. Именно это Claude получает от MCP-инструментов; ответ он пишет сам
на основе этого вывода.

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
