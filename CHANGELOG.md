# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security
- Hard per-fetch deadline: a watchdog shuts the socket down at `FRESH_WEB_TIMEOUT`, so a server that trickles bytes
  (slow-loris) can no longer hang `web_read` or keep research and search threads busy.
- Page-controlled metadata (title, author, site, redirect target, titles of skipped and unread results) is printed
  inside the `<untrusted-web-content>` envelope and flagged; printed URLs are percent-encoded; a folded `Location`
  header can no longer inject text.
- Look-alike fake envelope tags (U+2010 hyphens, fullwidth brackets, combining marks, Cyrillic/Greek letters) are removed.
- Crafted PDFs can no longer freeze the server: stream scanning is linear and each document has a time budget.
- The launchers run Python from the plugin folder, so modules in the caller's working directory are never imported;
  the Windows launcher enforces Python 3.9+ for `py -3` too.
- API keys, tokens and cookies are dropped when a redirect leaves the original origin (including https to http), and
  request bodies are never resent to another origin.

### Fixed
- `bin/fresh-web` is executable in git (it was 100644, so the plugin failed to start on Linux and macOS with EACCES).
- The HTTP `Last-Modified` header is no longer reported as the article's modified date; a date in the URL path is
  used when the page has none, and the header is shown separately as "server Last-Modified".
- `robots.txt` matching follows RFC 9309 (wildcards, `$`, longest match, Allow wins ties) on every Python version.
- `web_research` replaces off-topic sources with spare candidates instead of returning fewer sources.
- Deeply nested JSON (pages, JSON-LD, API responses, JSON-RPC lines) no longer raises `RecursionError`.
- Multi-member gzip bodies are decoded completely.
- Cancellations of finished or unknown requests are no longer kept in memory.
- `web_read` with `start` past the end says so.

### Changed
- `web_read` output: the first line is the requested `URL:`; title, author, site and `Redirected to:` are the first
  lines inside the envelope.
- CI starts each launcher with an MCP `initialize` request; 169 tests.

## [0.1.0] - 2026-11-21

First public release.

### Added
- Stdio MCP server in pure Python standard library (3.9+), no API keys, no telemetry.
- `web_search` tool: kinds `web`, `news`, `tech`; freshness `day`/`week`/`month`/`year`; dated, de-duplicated,
  freshness-aware ranking across DuckDuckGo, Bing News, Google News, Hacker News and Wikipedia.
- `web_read` tool: clean Markdown from HTML, RSS/Atom, JSON, plain text and simple PDFs, with published/modified dates
  and pagination (`start`).
- `web_research` tool: search, parallel reads and verbatim passages with `[n]` citations; off-topic sources are skipped.
- Optional backends: Brave Search API, Tavily API and self-hosted SearXNG.
- Untrusted-content envelope, invisible-character stripping and prompt-injection line flagging.
- SSRF guard (resolve once, public addresses only), per-hop redirect validation, response and decompression size caps.
- `robots.txt` support, per-host rate limiting, on-disk cache with TTLs and size bound.
- Command line: `search`, `read`, `research`, `doctor`, `clear-cache`.
- Claude Code plugin packaging: manifest, MCP launchers (`bin/fresh-web`, `bin/fresh-web.cmd`) and the `fresh-web` skill.
- 138 unit tests (no network required) and a GitHub Actions workflow for Linux, macOS and Windows on Python 3.9 and 3.13.

[Unreleased]: https://github.com/Vobank/fresh-web/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Vobank/fresh-web/releases/tag/v0.1.0
