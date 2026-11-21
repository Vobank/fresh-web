# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[0.1.0]: https://github.com/Vobank/fresh-web/releases/tag/v0.1.0
