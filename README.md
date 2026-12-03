# fresh-web

**Current, cited web access for Claude Code. No API keys, no accounts, no telemetry, nothing to `pip install`.**

[English](README.md) | [Русский](README.ru.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Türkçe](README.tr.md) | [Polski](README.pl.md) | [Українська](README.uk.md)

fresh-web is a Claude Code plugin that adds four tools: `web_search`, `web_read`, `web_research` and `package_intel`. It is written in pure Python standard library (3.9+) and runs as a stdio [MCP](https://modelcontextprotocol.io) server, so it also works in other MCP clients.

| Tool | What it does |
|---|---|
| `web_search` | Search the live web (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Results carry ISO dates when known. |
| `web_read` | Fetch a URL and return clean Markdown of HTML, RSS/Atom, JSON, plain text or simple PDFs, with published/modified dates. Long pages are paginated with `start`. |
| `web_research` | One call: search, read the top sources in parallel, return the most relevant **verbatim** passages with `[n]` citations and dates. Off-topic sources are skipped and replaced by the next result. No AI summarisation: Claude writes the answer. |
| `package_intel` | Check a project's dependencies (Python, npm, Rust, Go lockfiles): known vulnerabilities from OSV.dev with dated advisory links, latest version, deprecated / yanked flags. Sends only package names and versions. See [Dependency check](#dependency-check). |

A fourth tool, `web_verify`, checks a single claim (see [Checking a claim](#checking-a-claim)).

Everything a web page or search engine controls (text, title, author, site name, redirect target, result titles and
snippets, server error messages) is untrusted: it is wrapped in `<untrusted-web-content>` envelopes, invisible
characters are stripped, URLs are printed percent-encoded, and lines that look like prompt injection are flagged. Private network addresses are blocked,
`robots.txt` is respected (RFC 9309), and every fetch has a hard deadline.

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
The plugin starts the server through `bin/fresh-web` (`bin/fresh-web.cmd` on Windows). The launcher checks the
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

Search backends: DuckDuckGo (web, tech), Bing News RSS and Google News RSS (news; `web` with `day`/`week` freshness
also mixes in Bing News), Hacker News via Algolia (tech), Wikipedia (encyclopedic queries and as a fallback).
Optional, only if you configure them: Brave Search API, Tavily API, or your own SearXNG instance.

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

Only package names and exact versions are sent; ranges from a manifest (`flask>=2`) get a registry lookup but no
advisory check (pass the lockfile). Packages from another registry or index (a private npm registry, a Poetry/uv/Pipenv
source other than PyPI, a non-crates.io source) and Go modules matching `GOPRIVATE` / `GONOPROXY` / `GONOSUMDB` are
never sent. Requests are paced (at most 10 per second per API host), cached (registry data 6 h, OSV answers 1 h,
advisory documents by id and modification date for a week) and bounded (one 60-second budget per call, at most 80
advisory documents, `max_lookups` registry lookups with direct dependencies first, files up to 10 MB). Repository
archive status is not checked: GitHub's keyless API allows 60 requests an hour. From a terminal:
`python -m fresh_web packages path/to/project`.

## How it compares

fresh-web needs no API key and has no runtime dependencies; it renders JavaScript only as a fallback, with a browser
you already have (see [JavaScript pages](#javascript-pages)). A table against the reference `fetch` MCP server, Brave Search MCP, Tavily, Exa, Firecrawl and DuckDuckGo MCP servers, with advice on when another tool is the better pick: [docs/comparison.md](docs/comparison.md).

## Research quality

`web_research` picks passages without an LLM, so its relevance is measured offline: 44 questions in 14 languages
(en, ru, de, es, fr, pt, it, ja, zh, ko, ar, uk, tr, pl), each with 3–5 recorded pages labelled on- or off-topic and,
for on-topic pages, the passage that answers the question. Many are known hard cases: questions typed without
accents, "how does X work", Chinese and Japanese without spaces, Arabic articles, Turkish suffixes, acronyms (TEM, CES)
and names made of common words (La Liga, Die Hard). The real pipeline runs on them with a fake search engine and reader.

The relevance rules were developed on that benchmark, so it alone would flatter them. Two more sets check it:

- a **held-out set** (87 questions in the same 14 languages, 176 pages, each with an off-topic page) written by reviewers
  to catch rules that only fit the benchmark: names that look like other names or words (Indiana / India, Colombia /
  Colombo), titles made of common words, Japanese katakana names and Polish names in other cases;
- the **probes** (`bench/probes`, 74 questions, one page each, on- or off-topic) of three later reviews: 39 Japanese
  katakana words against their other spellings (ウイルス / コロナウィルス, キレイ / きれい) and near-misses (スペイン / スペース,
  インド / オンライン), 10 Polish case forms (w Niemczech / Niemcy, Gdańska / Gdańsk), 11 country names against their
  adjectives (Germany / German, España / españoles, Brasil / brasileiro; Indiana / Indian, Colombia / Colombo), and
  German, Russian, English, Spanish and French controls.

**None of the three is an untouched test set: all of them were used during development.** Reviews #24–#27 added rules
for the held-out set's misses; they reached 95.8 % precision there but made the probes worse than the rules of 86b0a3a
(38 of 60 right against 42). An ablation then switched every rule added since 86b0a3a on and off over all three sets,
also with the hard name gates replaced by soft penalties (no better: ×0.6 changes nothing, ×0.7 and up lets more
off-topic pages through than it saves). Rules that did not save at least two questions of the 191 were removed (the
short-passage penalty, hyphen-less names, the how-word of "how does X work", the English "used / matter / mean" frame
verbs, the bare-stem and k/c locative exceptions for Polish names, the middle-dot part check for katakana), and the
defects the probes found were fixed (katakana compounds, abbreviations that keep the rest of the word in order, emphasis
katakana such as キレイ, Polish -czech/-szech/-rzech locatives). The benchmark and held-out numbers went down a little
with the removed rules, and their test floors were lowered to match. The next review (#29) replaced the katakana
abbreviation rule with a short list (the generic one took スマイルホーム for スマホ), counted a katakana word only inside
one katakana word of the page (インデックスファンド is not インド), and restored three Polish forms (Gdańska / Gdańsk, w
Pradze / Praga, w Polsce / Polska but not "Polski Fiat"), adding its three Polish questions to the probes. Review #30 found that names, which had lost the stem rule, no longer
matched their adjectives ("German minimum wage" was dropped for "minimum wage in Germany", a regression against
86b0a3a); a name now matches its demonym (Mexico / Mexican, España / española, России / российский), and its eleven
questions joined the probes. The probes were used for these fixes too, so they are not less tuned than the other two
sets.

| Measure | Benchmark (44 q, 143 pages) | Held-out (87 q, 176 pages) | Probes (74 q, 74 pages) | All three (205 q) |
|---|---|---|---|---|
| Off-topic filter precision (dropped pages that were off-topic) | 88.7 % | 94.6 % | 72.4 % | 88.5 % |
| Off-topic filter recall (off-topic pages dropped) | 85.5 % | 80.5 % | 95.5 % | 84.1 % |
| On-topic pages kept | 93.2 % | 95.5 % | 84.6 % | 92.1 % |
| Golden recall@3 (answer passages among the 3 best passages) | 92.0 % | 96.0 % | 84.6 % | 91.8 % |
| Hit@1 (best passage contains an answer) | 97.7 % | 96.6 % | 84.6 % | 93.4 % |

Precision / recall / on-topic kept / recall@3 of the rules of 86b0a3a (before the benchmark existed), of 9af51f7
(before the ablation) and now, on the same sets:

| Set | 86b0a3a | 9af51f7 | Now |
|---|---|---|---|
| Benchmark | 78.4 / 72.7 / 87.5 / 87.5 % | 92.3 / 87.3 / 95.5 / 94.3 % | 88.7 / 85.5 / 93.2 / 92.0 % |
| Held-out | 84.8 / 64.4 / 88.8 / 88.5 % | 95.8 / 79.3 / 96.6 / 96.6 % | 94.6 / 80.5 / 95.5 / 96.0 % |
| Probes | 52.8 / 86.4 / 67.3 / 67.3 % | 41.0 / 72.7 / 55.8 / 55.8 % | 72.4 / 95.5 / 84.6 / 84.6 % |
| All three | 75.2 / 70.1 / 83.4 / 82.2 % | 81.6 / 81.1 / 86.9 / 84.4 % | 88.5 / 84.1 / 92.1 / 91.8 % |

**A blind check.** After the ablation, 80 more questions in 12 languages (282 pages, 60 % on-topic, realistic
confusers) were written by someone who never saw the code, and the result was measured once. That set is kept out of
the repository so it cannot be tuned on. Precision / recall / on-topic kept / recall@3 there: 86b0a3a 64.6 / 56.1 /
79.2 / 79.0 %, after the ablation 67.7 / 58.8 / 81.0 / 79.0 % (the same after reviews #29
and #30). So the
rules help a little on unseen questions, much less than the tables above suggest, and a lexical filter still lets
roughly two in five off-topic pages through: treat `web_research` passages as candidates to check, not as verified
answers.

The held-out recall is the realistic weak spot: the filter still lets through off-topic pages that share most of the
question's words (a dark-energy page for "Who discovered dark matter?"). Five of the probes' eight on-topic misses are
katakana words a page writes in Latin letters, hiragana or kanji (グーグル / Google, カツオ / かつお, ホタル / 蛍), which only a
dictionary would fix.

Run it with `python -m fresh_web.bench` (all three sets, per-language and per-hard-case tables; `--set held-out` or
`--set probes` for one set, `-v` lists every miss, `--json` for scripts). It takes well under a second and needs no
network; a unit test fails if any number of any set drops below its floor (exactly one more miss than now).

## Limitations

- **JavaScript is a fallback, not a browser session.** Only pages that look like empty app shells are rendered, and only
  when Chrome, Edge or Chromium is installed; content behind clicks, scrolling or a login stays out of reach, and other
  script-heavy pages are read as served. Nothing is rendered under `include_domains` / `exclude_domains`. If a page comes back nearly empty, try the site's RSS feed, docs or an article page.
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
| `blocked` error for a URL | The host resolves to a private/local address. Set `FRESH_WEB_ALLOW_PRIVATE=1` only if you really want that; fresh-web then reads such pages itself but never renders them with the browser, whose proxy stays public-only. |
| Note "rendering it with a local headless browser failed" | The page was too slow for what was left of `FRESH_WEB_TIMEOUT` after the fetch, other pages were being rendered, or the browser sent to another site; the text as served is returned and the failure is not cached, so retry (or raise `FRESH_WEB_TIMEOUT`). |
| `robots` error | Either the site's `robots.txt` disallows automated reading (choose another source, or set `FRESH_WEB_ROBOTS=ignore` if you have the right to), or its `robots.txt` answered with a server error or timed out, so RFC 9309 treats the whole site as disallowed for a short while: the message says how long; retry after that. In a `web_research` call with `include_domains` / `exclude_domains`, a host whose `robots.txt` redirects outside that scope is skipped for the call ("robots.txt redirected outside the domain scope"): loosen the domain lists or read the page with `web_read`. |
| Note "no local Chrome or Edge was found" | Install Chrome, Edge or Chromium, or set `FRESH_WEB_BROWSER` to its executable. On Linux as root, Chrome refuses to start with its sandbox on, and fresh-web never turns the sandbox off: run as a normal user. |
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

533 tests; they use local servers on `127.0.0.1` and fakes (a fake browser script for rendering), no internet. CI runs them on Linux, macOS and Windows with
Python 3.9 and 3.13, and starts each launcher with an MCP `initialize` request. See [SECURITY.md](SECURITY.md) for the threat model and [CHANGELOG.md](CHANGELOG.md).

## Also by Vobank

- [claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot): autopilot plugin family for Claude Code, and the shared `vobank` catalog.
- [claude-arms](https://github.com/Vobank/claude-arms)

## License

[MIT](LICENSE)