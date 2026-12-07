# fresh-web

**Current, cited web access for Claude Code. No API keys, no accounts, no telemetry, nothing to `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Website:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/en/index.html) — all Vobank plugins for Claude Code in one place

fresh-web is a Claude Code plugin that adds five tools: `web_search`, `web_read`, `web_research`, `web_verify` and `package_intel`. It is written in pure Python standard library (3.9+) and runs as a stdio [MCP](https://modelcontextprotocol.io) server, so it also works in other MCP clients.

| Tool | What it does |
|---|---|
| `web_search` | Search the live web (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Results carry ISO dates when known. |
| `web_read` | Fetch a URL and return clean Markdown of HTML, RSS/Atom, JSON, plain text or simple PDFs, with published/modified dates. Long pages are paginated with `start`. |
| `web_research` | One call: search, read the top sources in parallel, return the most relevant **verbatim** passages with `[n]` citations and dates. Off-topic sources are skipped and replaced by the next result. No AI summarisation: Claude writes the answer. |
| `web_verify` | Check one factual claim: searches for and against it, reads the sources, labels passages `supports` / `contradicts` / `unclear` with URL and date. See [Checking a claim](#checking-a-claim). |
| `package_intel` | Check a project's dependencies (Python, npm, Rust, Go lockfiles): known vulnerabilities from OSV.dev with dated advisory links, latest version, deprecated / yanked flags. Sends only package names and versions. See [Dependency check](#dependency-check). |


Everything a web page or search engine controls (text, title, author, site name, redirect target, result titles and
snippets, server error messages) is untrusted: it is wrapped in `<untrusted-web-content>` envelopes, invisible
characters are stripped, URLs are printed percent-encoded, and lines that look like prompt injection are flagged. Private network addresses are blocked,
`robots.txt` is respected (RFC 9309), and every fetch has a hard deadline.

## Why not just the built-in WebSearch/WebFetch?

Claude Code already has `WebSearch` and `WebFetch`, and for a quick lookup they are often enough. fresh-web adds what the code below does; it is not a faster or smarter search engine, and it scrapes public pages that can change (see [Limitations](#limitations)).

- **Keyless and engine-independent.** Several engines (DuckDuckGo, Bing, Bing/Google News, Hacker News, Wikipedia), a fallback when one fails, and a per-backend cool-down after a bot challenge or 429. It does not depend on the built-in search being offered for your plan, provider or region.
- **Dates and freshness.** `freshness` filters, results and pages carry ISO published/modified dates when known.
- **Cited research in one call.** `web_research` reads several sources in parallel and returns verbatim passages with `[n]` citations, trying to skip off-topic pages (imperfect, see [Research quality](#research-quality)); no second model summarises them.
- **Claim checking and dependency checks.** `web_verify` labels evidence for or against a claim; `package_intel` queries OSV.dev for vulnerabilities, deprecations and latest versions of your lockfiles.
- **Control.** `include_domains` / `exclude_domains`, a local cache, an SSRF guard (private addresses blocked, every redirect checked), `robots.txt`, untrusted-content envelopes, optional rendering of empty JavaScript shells, and no telemetry.

The built-in tools are enough when you need one quick answer or one known page, want zero setup, or when their summaries suffice. fresh-web costs a Python 3.9+ install and, for search, is only as reliable as the scraped engines.

## Install

### As a Claude Code plugin (recommended)

Via the shared Vobank catalog:

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Or directly from this repository:

```text
/plugin marketplace add Vobank/fresh-web
/plugin install fresh-web@vobank-web
```

`vobank` is the shared catalog of Vobank plugins; `vobank-web` is the catalog of this repository alone.
Either way you get the same plugin.

Requirement: Python 3.9+ on `PATH` (`python3` or `python`; on Windows the `py` launcher also works).
The plugin starts the server through `launcher/fresh-web` (`launcher/fresh-web.cmd` on Windows). The launcher checks the
Python version, runs from the plugin folder (never from your current directory, so a `fresh_web/` or `json.py` in a
project you opened cannot be imported instead) and sets `PYTHONPATH` itself.

## Try it

Ask Claude something that needs current information and name the plugin:

> What changed in Python this month? Use fresh-web

Claude calls `web_research`, which searches, reads the top sources in parallel and returns dated verbatim passages; Claude then answers with `[1]` `[2]` citations. Illustrative example of the answer (not real output; the content depends on the day):

```text
Python 3.15.2, the second maintenance release of 3.15, came out on 2026-10-25 [1].
A newer alpha, 3.16.0a2, was listed on 2026-11-10 [2].

[1] Python Release Python 3.15.2, python.org (2026-10-25)
[2] Python Release Python 3.16.0a2, python.org (2026-11-10)
```

Raw tool output and the command-line equivalents (`search`, `read`, `research`, `doctor`): [docs/examples.md](docs/examples.md).

## Other ways to install

### Claude Desktop (one click)

Download `fresh-web-mcp.mcpb` from the [latest release](https://github.com/Vobank/fresh-web/releases/latest) and
open it (or drag it into Claude Desktop's Settings → Extensions). It runs with your own Python 3.9+: on Windows
through the Python launcher `py` (the python.org installer adds it by default), on macOS and Linux as `python3`;
nothing is pip-installed. Settings (`FRESH_WEB_*`, see [Configuration](#configuration)) can live in the Vobank
profile `~/.claude/vobank.conf`, since a one-click extension has no environment of its own. `server.json` describes
the bundle for the [MCP Registry](https://registry.modelcontextprotocol.io) (`io.github.Vobank/fresh-web`). Build it
yourself with `python -I tools/build_mcpb.py` (writes `dist/fresh-web-mcp.mcpb`; the same sources give the same
bytes on every OS).

### From a clone, as a plain MCP server

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

On Windows use `C:\path\to\fresh-web\launcher\fresh-web.cmd`. Pass settings with `-e`, for example
`claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Other MCP clients

Any client that can launch a stdio server works. Generic configuration:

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

If you prefer to call Python directly, the package must be importable:
`"command": "python3", "args": ["-m", "fresh_web"], "env": {"PYTHONPATH": "/path/to/fresh-web"}`. Start it from the
fresh-web folder (for example with `"cwd"` if your client supports it): `python -m` imports from the current directory
first. The launchers do this for you.

Check that everything works (search backends are scraped and can break, see [Limitations](#limitations)):

In Claude Code, run `/fresh-web:doctor`: it runs the check through the plugin's own launcher. From a clone you can run
`launcher/fresh-web doctor` (`launcher\fresh-web.cmd doctor` on Windows); the launcher sets the paths itself.

It exits with code 1 and lists the problems when a search kind has no working primary backend, including when only
a fallback answered (with DuckDuckGo blocked, `web` searches would be answered by the fallback engine alone).
Its searches bypass the cache, so it shows the backends' current state, and it prints one line per backend:
`ok`, `cooling until HH:MM (after bot challenge)` or `failing: <reason>`.

## Tool parameters

- `web_search`: `query` (required), `kind` (`web`|`news`|`tech`, default `web`), `freshness`
  (`any`|`day`|`week`|`month`|`year`, default `any`), `max_results` (1-25, default 8), `include_domains`,
  `exclude_domains` (see below).
- `web_read`: `url` (required), `max_chars` (500-100000, default 12000), `start` (offset, default 0),
  `links` (`dedupe`|`inline`|`none`, default `dedupe`). Offsets count characters of the page text itself; injection
  markers are added only to the part returned by each call (and do not shift later offsets).
- `web_research`: `question` (required), `freshness`, `max_sources` (1-8, default 5), `kind`
  (`auto`|`web`|`news`|`tech`, default `auto`), `max_chars` (2000-30000, default 9000), `include_domains`,
  `exclude_domains`.
- `package_intel`: `path` (absolute path of a project directory or dependency file) or `content` + `filename`,
  `registry` (default `true`; `false` asks OSV.dev only), `max_lookups` (1-300, default 100), `max_chars`
  (2000-60000, default 12000).

- `web_verify`: `claim` (required, one factual statement), `max_sources` (1-8, default 5).

### Checking a claim

`web_verify` builds 2-3 searches from the claim (the claim itself, its names, numbers and dates, and a contrasting
query such as "... myth OR false"), reads the top sources through the same reader as `web_read`, and returns passages
that address the claim, each labelled `supports`, `contradicts` or `unclear` with the source URL and date.

The labels come from conservative lexical rules only, with no model call: a passage `supports` the claim when it
covers most of its words and its numbers, years, months and negation agree; it `contradicts` when a year, month or
number differs about the same subject or when it negates the claim (or states it without the claim's negation);
hedged wording ("may", "reportedly"), partial overlap, reference lists and tables stay `unclear` or are skipped.
The evidence summary only counts sources ("2 sources appear to support, 1 contradicts: read them") and never says
a claim is true or false. Several sources can repeat one origin, and the rules do not understand paraphrase, so
read the passages and prefer primary sources.

Domain scoping (`web_search` and `web_research`):

| Parameter | Value | Effect |
|---|---|---|
| `include_domains` | up to 10 hostnames, e.g. `["python.org"]` | Only results from these sites. A domain matches itself and its subdomains (`python.org` covers `docs.python.org`, never `evilpython.org`). |
| `exclude_domains` | up to 10 hostnames | Drop results from these sites and their subdomains. Exclusion wins over inclusion. |

Entries are plain hostnames: no scheme, path, port, wildcard or IP address; case and a leading `www.` are ignored, and
internationalised names match in either spelling (`bücher.de` = `xn--bcher-kva.de`; as IDNA2008 writes them, so
`straße.de` is not `strasse.de`; full-width letters are read as browsers read them, a trailing dot is dropped, and a name with a soft hyphen, an
invisible joiner or another character a hostname cannot have is rejected with that character named; the middle dots
IDNA2008 allows in context, as in `il·lustracio.cat`, are kept). Every fetch connects to that same ASCII form of the host, so the host the scope
checked is the host that is contacted, and a result whose host Python's older IDNA2003 reading would send elsewhere is
dropped if either reading is excluded. Engines that understand
`site:` get it in the query (DuckDuckGo one site per query, at most 3 queries; Bing News, Google News and Brave
`(site:a OR site:b)`; Tavily its own domain parameters); Hacker News and SearXNG do not, and Wikipedia is skipped
when it cannot match. Every result is filtered again afterwards, and `web_research` filters its candidates before
reading them; every redirect hop is checked before it is contacted, and a page that redirects outside the scope is
listed as unread, not cited. When some of DuckDuckGo's per-site queries fail or time out, the output says so and the
incomplete result is not cached. If the scope leaves nothing, the output says so and how many results were filtered out.

Search backends: DuckDuckGo (web, tech) with Bing web results (HTML) as the second general engine, Bing News
RSS and Google News RSS (news; `web` with `day`/`week` freshness also mixes in Bing News), Hacker News via
Algolia (tech), Wikipedia (encyclopedic queries and as a fallback). Optional, only if you configure them:
Brave Search API, Tavily API, or your own SearXNG instance.

Each answer names the backends that produced it. A backend that serves a bot challenge or HTTP 403/429 rests for 10
minutes (twice as long after each further block, up to an hour; a success clears it) and is not asked meanwhile, so a
block is not prolonged by retries; the state is kept in the cache directory and shared by server processes. When a
primary backend failed, the result says `Degraded:`, is cached for at most 60 seconds, and Bing web results (then
Wikipedia, if still thin) fill in. `web_research` with `kind=auto` also searches news for questions about this week,
today or the latest news, and as a fallback when web search found nothing.

Search region: when `FRESH_WEB_REGION` is not set (or is `auto`), each query is searched in the region of the language
it is written in, so that local official pages (government, local projects, local encyclopedias) can rank. A
non-Latin script decides when it makes up the clear majority of the letters, or when it has words only its speakers
write next to Latin names (Japanese or Korean particles and endings, Chinese function characters,
Cyrillic function words, unless the Latin part reads as English: "Как настроить nginx
reverse proxy", "React useEffect 使い方"): Cyrillic goes to `ru-RU` (`uk-UA` with ї є ґ or Ukrainian words such as
"що", "з"; `bg-BG` for Bulgarian), kana and Japanese-only kanji to `ja-JP`, hangul to `ko-KR`, Han with Chinese-only
forms or function characters to `zh-CN` / `zh-TW`, Arabic, Hebrew, Greek and Thai to their regions. A Latin-script
question switches only with an own function word of the language and a clear lead over every other language; words
several languages share ("que", "la", "por") are never one language's own evidence: German `de-DE`, French `fr-FR`,
Spanish `es-ES`, Portuguese `pt-BR`, Italian `it-IT`, Polish `pl-PL`, Turkish `tr-TR`. Anything less certain keeps
`en-US`: an English frame ("Who is Зеленский", "Je ne sais quoi meaning", "Ich bin ein Berliner speech"), Han text
that Chinese and Japanese write alike ("宮崎駿"), Spanish-or-French and Spanish-or-Portuguese ties ("que hora es en
madrid", "Por que a Terra gira"), short keyword queries ("Rezept für Kartoffelsalat"), Belarusian, Persian, Hindi,
and Serbian or Kazakh text with letters Russian lacks (ђ ј љ њ ћ џ, ә ғ қ ң ө ұ ү һ); Cyrillic without such letters
("Београд вести", "Алматы ауа райы") is read as Russian. A query in another script that also names something in
Latin letters (a word of three letters or more outside `site:` and URLs, as in «Какая последняя версия Python») is
sent to DuckDuckGo twice: its own region first (html, then lite), then `en-US` (one request, to the endpoint that
answered, and only while enough of the time budget is left), merged rank by rank, so the English official
documentation is not lost. This one extra request is made for such queries only, and not while DuckDuckGo has been
blocked recently; a block met by the second request rests DuckDuckGo like any other, and an answer whose second
request failed is cached for 60 seconds. Latin-script languages get one request: their false positives are vetoed
instead, and the shared DuckDuckGo rate limit is the scarcer resource. Bing, the news backends and SearXNG use the
query's region; domain-scoped searches ask one region. The cache key includes the region(s). A configured
`FRESH_WEB_REGION` is used as it is, for every query.

## Configuration

Everything is optional and read from environment variables: timeouts, size limits, robots.txt handling, cache, region, backend allow/deny lists, optional Brave / Tavily / SearXNG backends and more. Full table with defaults and ranges: [docs/configuration.md](docs/configuration.md).

The same settings can live in the Vobank family profile, `~/.claude/vobank.conf` (`$CLAUDE_CONFIG_DIR/vobank.conf`), one
section per product; a key is the variable without `FRESH_WEB_`, in lower case:

```ini
[fresh-web]
region = de-DE
render = off
```

An environment variable always wins over the file. Section names ignore case; `#` and `;` start a comment. API keys stay
in the environment (the file never sets them). A relative `CLAUDE_CONFIG_DIR` reads no profile. Settings that can weaken safety (`allow_private`, `robots`, `flag_injection`, `browser`, `searxng_url`) are
taken from the file only when no other user can write it (POSIX; on Windows there is no such check). `fresh-web doctor`
shows what the file set, with its line, what it ignored and why, and every weakened setting with its source.

## JavaScript pages

Some sites send an empty page (`<div id="root"></div>` plus scripts) and build the content in the browser. When a
page fetched the normal way yields almost no text and looks like such an app shell (an empty mount point, an "enable
JavaScript" notice or nothing but a front-end bundle; never a page with a password field or a meta refresh),
fresh-web renders it once more with a Chrome, Edge or Chromium already installed on your computer, in headless mode,
and reads the rendered page. A note in the output says so. Every other page takes exactly the old path: no browser is
looked for or started.

- The browser reaches the network only through a proxy that fresh-web starts on `127.0.0.1` for that one render and
  that applies the same address check as every other fetch: the page's scripts, images, iframes, fetch/XHR calls and
  websockets cannot reach localhost, your LAN or cloud metadata addresses. Details:
  [SECURITY.md](SECURITY.md#javascript-rendering).
- That holds with `FRESH_WEB_ALLOW_PRIVATE=1` too: the option lets fresh-web itself read a private page, but the
  browser's proxy stays public-only, and a page on a private address is read as served, never rendered.
- It runs with a fresh temporary profile (your own browser profile, cookies and logins are never used) and its sandbox
  on; it is killed together with all its child processes when the time runs out, and the profile is deleted afterwards.
  Fetching and rendering together stay within `FRESH_WEB_TIMEOUT`: the render gets what the fetch left, and a page that
  could not be rendered in time is read as served, with a note (a transient failure is not cached; one that will
  repeat, such as no usable browser, is). On Windows, if a Job object cannot be used, the browser is killed with
  `taskkill /T`, which can miss a child that was already orphaned; with one, the browser's processes together may use
  at most `FRESH_WEB_RENDER_MAX_MEM_MB` (default 2048) MB of memory, and a page that needs more is read as served,
  with a note.
- With `include_domains` / `exclude_domains` (`web_research`) nothing is rendered: the browser fetches the page again on
  its own and could be sent out of the scope. A render is also dropped, with a note, when the page sent the browser to
  another site, when its own host answered with an error, or when it did not use the proxy (detected from its DOM
  and the proxy's record, not in every case; see [SECURITY.md](SECURITY.md#javascript-rendering)). A Chrome or Edge
  with an enterprise proxy policy is not used for rendering (`doctor` says so).
- `FRESH_WEB_RENDER=off` turns this off; `FRESH_WEB_BROWSER` points to a specific browser executable. Without a
  browser, pages are read as before and the note says how to enable rendering. `python -m fresh_web doctor` shows
  which browser is used.

## Dependency check

`package_intel` reads a project's dependency files and reports, per package, the version in use against the latest
stable release, deprecated / yanked / retracted flags, and known vulnerabilities from [OSV.dev](https://osv.dev)
(advisory id with its CVE, severity with the CVSS 3.x base score computed locally, published and modified dates, the
fixed version and the `osv.dev` URL to cite). Pass `path` (absolute: a project directory, whose top level and
`requirements/` folder are scanned, or one file) or `content` with `filename`.

| Ecosystem | Files | Advisories | Registry facts |
|---|---|---|---|
| PyPI | `requirements*.txt`, `constraints*.txt`, `pyproject.toml`, `poetry.lock`, `uv.lock`, `Pipfile.lock` | OSV.dev | `pypi.org` JSON (yanked, release date, "Inactive" classifier) and release RSS (latest) |
| npm | `package-lock.json`, `npm-shrinkwrap.json` (v1-v3) | OSV.dev | `registry.npmjs.org` dist-tags (latest) and version document (deprecation message) |
| crates.io | `Cargo.lock` | OSV.dev | `index.crates.io` sparse index (latest, yanked), the CDN files cargo reads, not the rate-limited web API |
| Go | `go.sum` (and `go.mod` beside it) | OSV.dev | `proxy.golang.org` (latest, `// Deprecated:` and `retract` of the latest `go.mod`) |

Only package names and exact versions are sent; ranges from a manifest (`flask>=2`) get a registry lookup but
no advisory check (pass the lockfile). Packages from another registry or index (a private npm registry, a
Poetry/uv/Pipenv source other than PyPI, a non-crates.io source; `--index-url`, `-i` or `--extra-index-url` in
a requirements file, an `index-url` in `pip.conf`, a `[[tool.uv.index]]` / `[[tool.poetry.source]]` table, a
`registry=` line in `.npmrc`; with such a declaration the packages of that ecosystem, or of that npm scope,
are all treated as private; settings that live only in your shell, such as `PIP_INDEX_URL` or npm environment
variables, are not visible to the server) and Go modules matching `GOPRIVATE` / `GONOPROXY` / `GONOSUMDB` are
never sent. Requests are paced (at most 10 per second per API host), cached (registry data 6 h, OSV answers 1
h, advisory documents by id and modification date for a week) and bounded (one 60-second budget per call, at
most 80 advisory documents, `max_lookups` registry lookups with direct dependencies first, files up to 10 MB).
Repository archive status is not checked: GitHub's keyless API allows 60 requests an hour. From a terminal:
`python -m fresh_web packages path/to/project`.

## How it compares

fresh-web needs no API key and has no runtime dependencies; it renders JavaScript only as a fallback, with a browser
you already have (see [JavaScript pages](#javascript-pages)). A table against the reference `fetch` MCP server, Brave Search MCP, Tavily, Exa, Firecrawl and DuckDuckGo MCP servers, with advice on when another tool is the better pick: [docs/comparison.md](docs/comparison.md).

## Research quality

`web_research` picks passages without an LLM: it skips pages that look off-topic for the question (names that must
match, numbers, accents, CJK without spaces, word forms such as Germany / German) and fills the slot with the next
result. Relevance is measured offline on 215 recorded questions in 14 languages (a benchmark, a held-out set and a set
of probes; `python -m fresh_web.bench`, no network, under a second):

| Set | Filter precision | Filter recall | On-topic kept | Recall@3 | Hit@1 |
|---|---|---|---|---|---|
| Benchmark (44 q) | 88.7 % | 85.5 % | 93.2 % | 92.0 % | 97.7 % |
| Held-out (87 q) | 94.6 % | 80.5 % | 95.5 % | 96.0 % | 96.6 % |
| Probes (84 q) | 75.7 % | 96.6 % | 83.6 % | 83.6 % | 83.6 % |

All three sets were used during development, so they flatter the rules. A further 80 questions written blind by
someone who never saw the code (a set kept outside the repository, measured once after the ablation described in the
history; the date was not recorded) gave filter recall 58.8 % and precision 67.7 %: a lexical filter still lets roughly
two in five off-topic pages through, so the blind figures cannot be reproduced from this repo. Treat `web_research`
passages as candidates to check, not verified answers. A question in a non-Latin script that asks about nothing but a
version, a release, a download, an install or an update of a program (besides the program's name, version numbers,
years and the words it asks with, such as «как», «последняя», «версия», «скачать», it has no other word: «Как
установить моды на майнкрафт» or «Как скачать убунту сервер» is judged as before) is matched against that program's own English release page
(python.org/downloads/ for «Какая последняя версия питона?») by the names it writes in Latin letters or, for Russian
and Ukrainian, through a short list of names written in Cyrillic, and by its numbers; any other page (another page of
the site, a platform such as GitHub or YouTube, a forum, a bug tracker, a store) is judged by the question's own words,
as before. A page needs every version-like number of the question, in its title when the title has numbers; a year
given as a date («в 2026 году») is not required. Known misses: «мак» is no name, so «на мак» is judged as before, and
a few names are everyday words too (питон, раст).

Per-language tables, the ablation and the review history: [docs/research-quality.md](docs/research-quality.md).

## Limitations

- **JavaScript is a fallback, not a browser session.** Only pages that look like empty app shells are rendered, and only
  when Chrome, Edge or Chromium is installed; content behind clicks, scrolling or a login stays out of reach, and other
  script-heavy pages are read as served. Nothing is rendered under `include_domains` / `exclude_domains`. If a page comes back nearly empty, try the site's RSS feed, docs or an article page.
- **Search backends are scraped.** DuckDuckGo HTML and Bing web/news and Google News pages are not stable APIs and can change or start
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
| `blocked` error for a URL | The host resolves to a private/local address. Set `FRESH_WEB_ALLOW_PRIVATE=1` only if you really want that; fresh-web then reads such pages itself but never renders them with the browser, whose proxy stays public-only. |
| Note "rendering it with a local headless browser failed" | The page was too slow for what was left of `FRESH_WEB_TIMEOUT` after the fetch, other pages were being rendered, or the browser sent to another site; the text as served is returned and the failure is not cached, so retry (or raise `FRESH_WEB_TIMEOUT`). |
| `robots` error | Either the site's `robots.txt` disallows automated reading (choose another source, or set `FRESH_WEB_ROBOTS=ignore` if you have the right to), or its `robots.txt` answered with a server error or timed out, so RFC 9309 treats the whole site as disallowed for a short while: the message says how long; retry after that. In a `web_research` call with `include_domains` / `exclude_domains`, a host whose `robots.txt` redirects outside that scope is skipped for the call ("robots.txt redirected outside the domain scope"): loosen the domain lists or read the page with `web_read`. |
| Note "no local Chrome or Edge was found" | Install Chrome, Edge or Chromium, or set `FRESH_WEB_BROWSER` to its executable. On Linux as root, Chrome refuses to start with its sandbox on, and fresh-web never turns the sandbox off: run as a normal user. |
| Stale answers | Lower `FRESH_WEB_READ_TTL` / `FRESH_WEB_SEARCH_TTL` or run `python -m fresh_web clear-cache`. |
| `Python 3.9+ not found` | Install Python and make sure `python3` or `python` is on `PATH`. |
| Garbled output on Windows terminal | Use `python -X utf8`; the MCP server itself always speaks UTF-8. |
| Server does not start in the client | Run `launcher/fresh-web --version` in a terminal; set `FRESH_WEB_LOG_LEVEL=INFO` and read stderr. |

## Privacy

fresh-web has no telemetry and no accounts. It makes requests only on behalf of your tool calls:

- Search: `html.duckduckgo.com` and `lite.duckduckgo.com` (web, tech), `www.bing.com` (news; web when DuckDuckGo fails or answers thinly), `news.google.com` (news),
  `hn.algolia.com` (tech), `<lang>.wikipedia.org` (encyclopedic queries and fallback).
- Optional, only when configured: `api.search.brave.com` (your Brave key), `api.tavily.com` (your Tavily key), your SearXNG URL.
- Reading: the page URLs themselves, plus `/robots.txt` of each origin read.
- `package_intel`: package names and exact versions (nothing else from your files: no paths, project names or file
  contents) to `api.osv.dev` and, unless `registry: false`, to `pypi.org`, `registry.npmjs.org`, `index.crates.io` and
  `proxy.golang.org`. These services learn which packages a project uses, which can reveal internal package names:
  packages from private registries and `GOPRIVATE` modules are skipped, but a private package published under a
  public-looking name in a requirements file is sent. Pass `content` with the private names removed if that matters.
- JavaScript rendering (only for app-shell pages, see above): the local browser loads the page's scripts, images and
  API calls from whatever public hosts the page uses, and the browser may contact its vendor's own services (Google's
  for Chrome, Microsoft's for Edge); all of it through fresh-web's address guard, with a throw-away profile.

Your query text is sent to the search engines above. The default User-Agent identifies the tool and version.
A local cache (search results, pages, robots.txt) is kept in the cache directory; `python -m fresh_web clear-cache` deletes it.

## Development

```bash
python -m unittest discover -s tests -t .
```

The tests use local servers on `127.0.0.1` and fakes (a fake browser script for rendering), no internet. CI runs them on Linux, macOS and Windows with
Python 3.9 and 3.13, and starts each launcher with an MCP `initialize` request. See [SECURITY.md](SECURITY.md) for the threat model and [CHANGELOG.md](CHANGELOG.md).

## Releasing

1. Bump `version` in `.claude-plugin/plugin.json`.
2. In `CHANGELOG.md` rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` (and add a fresh empty `[Unreleased]`).
3. Commit, then create a signed tag: `git tag -s vX.Y.Z -m "vX.Y.Z"`.
4. Push the tag: `git push origin vX.Y.Z`.

The `release` workflow then runs the tests, checks that the tag equals the plugin version and that the changelog has
the section, builds the plugin zip with `SHA256SUMS`, and publishes a GitHub Release with that section as notes.

## Also by Vobank

- [claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot): autopilot plugin family for Claude Code, and the shared `vobank` catalog.
- [claude-arms](https://github.com/Vobank/claude-arms)

## License

[MIT](LICENSE)