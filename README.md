# fresh-web

**Current, cited web access for Claude Code. No API keys, no accounts, no telemetry, nothing to `pip install`.**

[English](README.md) | [Русский](README.ru.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Türkçe](README.tr.md) | [Polski](README.pl.md) | [Українська](README.uk.md)

fresh-web is a Claude Code plugin and a stdio [MCP](https://modelcontextprotocol.io) server written in pure Python
standard library (3.9+). It gives the model three tools:

| Tool | What it does |
|---|---|
| `web_search` | Search the live web (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Results carry ISO dates when known. |
| `web_read` | Fetch a URL and return clean Markdown of HTML, RSS/Atom, JSON, plain text or simple PDFs, with published/modified dates. Long pages are paginated with `start`. |
| `web_research` | One call: search, read the top sources in parallel, return the most relevant **verbatim** passages with `[n]` citations and dates. Off-topic sources are skipped and replaced by the next result. No AI summarisation: Claude writes the answer. |

Everything a web page or search engine controls (text, title, author, site name, redirect target, result titles and
snippets, server error messages) is untrusted: it is wrapped in `<untrusted-web-content>` envelopes, invisible
characters are stripped, URLs are printed percent-encoded, and lines that look like prompt injection are flagged. Private network addresses are blocked,
`robots.txt` is respected (RFC 9309), and every fetch has a hard deadline.

## Install

### As a Claude Code plugin (recommended)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Requirement: Python 3.9+ on `PATH` (`python3` or `python`; on Windows the `py` launcher also works).
The plugin starts the server through `bin/fresh-web` (`bin/fresh-web.cmd` on Windows). The launcher checks the
Python version, runs from the plugin folder (never from your current directory, so a `fresh_web/` or `json.py` in a
project you opened cannot be imported instead) and sets `PYTHONPATH` itself.

### From a clone, as a plain MCP server

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/bin/fresh-web
```

On Windows use `C:\path\to\fresh-web\bin\fresh-web.cmd`. Pass settings with `-e`, for example
`claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/bin/fresh-web`.

### Other MCP clients

Any client that can launch a stdio server works. Generic configuration:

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

If you prefer to call Python directly, the package must be importable:
`"command": "python3", "args": ["-m", "fresh_web"], "env": {"PYTHONPATH": "/path/to/fresh-web"}`. Start it from the
fresh-web folder (for example with `"cwd"` if your client supports it): `python -m` imports from the current directory
first. The launchers do this for you.

Check that everything works (search backends are scraped and can break, see [Limitations](#limitations)):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

It exits with code 1 and lists the problems when a search kind has no working primary backend, including when only
a fallback answered (with DuckDuckGo blocked, `web` searches would return Wikipedia articles alone).
Its searches bypass the cache, so it shows the backends' current state.

## Example output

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

(Trimmed. Results depend on the day and on what the search engines return.)

The same three commands exist on the command line: `search`, `read`, `research`, plus `doctor`, `clear-cache`
and `--version`. With no subcommand, `python -m fresh_web` runs the MCP server.

## Tool parameters

- `web_search`: `query` (required), `kind` (`web`|`news`|`tech`, default `web`), `freshness`
  (`any`|`day`|`week`|`month`|`year`, default `any`), `max_results` (1-25, default 8).
- `web_read`: `url` (required), `max_chars` (500-100000, default 12000), `start` (offset, default 0),
  `links` (`dedupe`|`inline`|`none`, default `dedupe`). Offsets count characters of the page text itself; injection
  markers are added only to the part returned by each call (and do not shift later offsets).
- `web_research`: `question` (required), `freshness`, `max_sources` (1-8, default 5), `kind`
  (`auto`|`web`|`news`|`tech`, default `auto`), `max_chars` (2000-30000, default 9000).

Search backends: DuckDuckGo (web, tech), Bing News RSS and Google News RSS (news; `web` with `day`/`week` freshness
also mixes in Bing News), Hacker News via Algolia (tech), Wikipedia (encyclopedic queries and as a fallback).
Optional, only if you configure them: Brave Search API, Tavily API, or your own SearXNG instance.

## Configuration

Everything is optional and read from environment variables. Out-of-range numbers are clamped to the range shown.

| Variable | Default | Range / values | Meaning |
|---|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | 2-120 seconds | Hard deadline for one fetch (including redirects); enforced even if a server trickles bytes. |
| `FRESH_WEB_MAX_BYTES` | `5000000` | 50000-50000000 | Maximum response body read (and decompressed) per fetch. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | 0-20 | Redirect hops followed; each hop is re-validated. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | `1/true/yes/on`, `0/false/no/off` | Allow localhost / private / link-local addresses. Off by default. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` or `ignore` | Honour `robots.txt` when reading pages. |
| `FRESH_WEB_CACHE` | `1` | boolean | Enable the on-disk cache. |
| `FRESH_WEB_CACHE_DIR` | per-user cache dir | path | Windows: `%LOCALAPPDATA%\fresh-web\Cache`; macOS: `~/Library/Caches/fresh-web`; Linux: `$XDG_CACHE_HOME/fresh-web` or `~/.cache/fresh-web`. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | 1-100000 | Cache size bound (old entries are pruned). |
| `FRESH_WEB_READ_TTL` | `3600` | 0-2592000 seconds | How long a read page is served from cache (0 disables). |
| `FRESH_WEB_SEARCH_TTL` | `900` | 0-604800 seconds | How long search results are cached (`freshness=day` is capped at 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | 0-30 seconds | Minimum gap between request starts to the same host. |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | string | User-Agent sent with requests. `robots.txt` is always matched for the product token `fresh-web` (its own group, else `*`), whatever this is set to. |
| `FRESH_WEB_REGION` | `en-US` | locale such as `de-DE` | Search region and `Accept-Language`. |
| `FRESH_WEB_WIKI_LANG` | language part of region | e.g. `de` | Wikipedia language edition for Latin-script queries (a question that reads as French, Spanish, Portuguese, German, Italian, Turkish or Polish goes to that edition); queries in another script (Cyrillic, CJK, Arabic, Hebrew, Greek, Devanagari, Thai) go to that script's edition. |
| `FRESH_WEB_BACKENDS` | empty (all) | comma list | Allow-list of backend names. |
| `FRESH_WEB_DISABLE_BACKENDS` | empty | comma list | Deny-list of backend names (e.g. `google-news`). |
| `BRAVE_API_KEY` | empty | key | Adds Brave Search as an extra backend. |
| `TAVILY_API_KEY` | empty | key | Adds Tavily as an extra backend. |
| `FRESH_WEB_SEARXNG_URL` (or `SEARXNG_URL`) | empty | URL | Adds your SearXNG instance (may be on a private address). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | boolean | Flag instruction-like lines in output. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Python log level | Logs go to stderr. |

## How it compares

Honest, short, and limited to what is widely known. Alternatives change; check their docs. "fresh-web" cells describe
what this repository's code does.

| | fresh-web | Reference `fetch` MCP server | Brave Search MCP | Tavily | Exa | Firecrawl | DuckDuckGo MCP servers |
|---|---|---|---|---|---|---|---|
| Needs an API key | No | No | Yes (Brave API key) | Yes | Yes | Yes for the hosted API | No |
| Web search | Yes (scraped, keyless) | No (fetches a given URL) | Yes | Yes | Yes | Yes | Yes |
| News with dates | Yes (Bing/Google News RSS) | No | Yes (news endpoint) | Yes (news topic) | Varies by plan/endpoint | Varies | Usually basic |
| Page reading, incl. PDF | HTML, feeds, JSON, simple PDF | HTML to Markdown | Search only | Extraction API | Contents API | Yes, including JS rendering | Often a basic page fetch |
| Cited multi-source research in one call | Yes (verbatim passages, `[n]`) | No | No | Search with answers/extract | Search with contents | Separate crawl/extract/search | No |
| Prompt-injection defenses | Envelope (text and page metadata), invisible-text stripping, line flagging | Not documented as a feature | Not documented as a feature | Not documented as a feature | Not documented as a feature | Not documented as a feature | Not documented as a feature |
| Private-IP / SSRF blocking | Yes (resolve-once guard) | The reference server warns about local access; it is not blocked by default | n/a (hosted API) | n/a (hosted API) | n/a (hosted API) | n/a (hosted API) | Varies |
| JavaScript rendering | No | No | n/a | Hosted extraction | Hosted | Yes | No |
| Runtime dependencies | None (stdlib, Python 3.9+) | Python/Node package | Node package | Hosted service | Hosted service | Hosted service or self-host | Package-dependent |

When another tool is the better pick: you need JavaScript-rendered pages, a large commercial index, or SLAs
(use a hosted service); you only need to fetch known URLs (the reference fetch server is simpler).

## Limitations

- **No JavaScript rendering.** Single-page apps may come back nearly empty. Try the site's RSS feed, docs or an article page.
- **Search backends are scraped.** DuckDuckGo HTML and Bing/Google News pages are not stable APIs and can change or start
  blocking. Run `python -m fresh_web doctor` to see which backends answer; use `FRESH_WEB_BACKENDS` /
  `FRESH_WEB_DISABLE_BACKENDS`, or add a Brave/Tavily key or a SearXNG instance for resilience.
- **Google News links are JavaScript redirects** and cannot be read. The result is marked and shows the publisher; search that site instead.
- **Research relevance is lexical.** `web_research` ranks passages by term overlap, not by understanding, and may include weakly related sources; Claude must verify. Chinese, Japanese and Korean text is matched by character bigrams, without a dictionary.
- **PDFs:** only simple text PDFs are extracted; scanned or complex PDFs may yield nothing (a hint suggests an HTML abstract page when one exists). Text follows the page tree; if that cannot be followed, it is in file order and a note says so.
- Respecting `robots.txt` means some news sites cannot be read; the failure is reported. A site whose `robots.txt` answers with a server error (5xx), or gives no answer within 8 seconds, is skipped for 2 minutes (RFC 9309) and the error says how long is left. If the host cannot be reached at all (DNS, connection, TLS), that network error is reported for the page itself; nothing is remembered.
- **Pathological markup** (hundreds of thousands of elements, extreme nesting) is rendered within a fixed budget; if the
  budget runs out, the text is cut short and a note says so.
- **JSON-RPC batches** are accepted only for MCP protocol revisions before 2025-06-18, which removed them.

## Troubleshooting

| Symptom | What to do |
|---|---|
| "every backend failed" / no results | Run `python -m fresh_web doctor`. Retry later, switch `kind`, or configure an extra backend. |
| `blocked` error for a URL | The host resolves to a private/local address. Set `FRESH_WEB_ALLOW_PRIVATE=1` only if you really want that. |
| `robots` error | Either the site's `robots.txt` disallows automated reading (choose another source, or set `FRESH_WEB_ROBOTS=ignore` if you have the right to), or its `robots.txt` answered with a server error or timed out, so RFC 9309 treats the whole site as disallowed for a short while: the message says how long; retry after that. |
| Stale answers | Lower `FRESH_WEB_READ_TTL` / `FRESH_WEB_SEARCH_TTL` or run `python -m fresh_web clear-cache`. |
| `Python 3.9+ not found` | Install Python and make sure `python3` or `python` is on `PATH`. |
| Garbled output on Windows terminal | Use `python -X utf8`; the MCP server itself always speaks UTF-8. |
| Server does not start in the client | Run `bin/fresh-web --version` in a terminal; set `FRESH_WEB_LOG_LEVEL=INFO` and read stderr. |

## Privacy

fresh-web has no telemetry and no accounts. It makes requests only on behalf of your tool calls:

- Search: `html.duckduckgo.com` and `lite.duckduckgo.com` (web, tech), `www.bing.com` (news), `news.google.com` (news),
  `hn.algolia.com` (tech), `<lang>.wikipedia.org` (encyclopedic queries and fallback).
- Optional, only when configured: `api.search.brave.com` (your Brave key), `api.tavily.com` (your Tavily key), your SearXNG URL.
- Reading: the page URLs themselves, plus `/robots.txt` of each origin read.

Your query text is sent to the search engines above. The default User-Agent identifies the tool and version.
A local cache (search results, pages, robots.txt) is kept in the cache directory; `python -m fresh_web clear-cache` deletes it.

## Development

```bash
python -m unittest discover -s tests -t .
```

283 tests; they use local servers on `127.0.0.1` and fakes, no internet. CI runs them on Linux, macOS and Windows with
Python 3.9 and 3.13, and starts each launcher with an MCP `initialize` request. See [SECURITY.md](SECURITY.md) for the threat model and [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
