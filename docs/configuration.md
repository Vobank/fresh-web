# Configuration

[English](configuration.md) | [Русский](configuration.ru.md) | [Back to README](../README.md)

Everything is optional and read from environment variables. Out-of-range numbers are clamped to the range shown.
For the plugin, set them in the environment Claude Code starts from; for `claude mcp add`, pass them with `-e`.
Or put them in the family profile `~/.claude/vobank.conf`, section `[fresh-web]`, key = the name without `FRESH_WEB_` in
lower case (rules: [README](../README.md#configuration)); an environment variable wins over the file.

| Variable | Default | Range / values | Meaning |
|---|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | 2-120 seconds | Hard deadline for one fetch (including redirects); enforced even if a server trickles bytes. |
| `FRESH_WEB_MAX_BYTES` | `5000000` | 50000-50000000 | Maximum response body read (and decompressed) per fetch. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | 0-20 | Redirect hops followed; each hop is re-validated. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | `1/true/yes/on`, `0/false/no/off` | Allow localhost / private / link-local addresses. Off by default. Applies to fresh-web's own fetches only: the JavaScript-rendering browser stays public-only and a private page is never rendered. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` or `ignore` | Honour `robots.txt` when reading pages. |
| `FRESH_WEB_RENDER` | `auto` | `auto` or `off` | `auto`: an HTML page that yields almost no text and looks like an empty JavaScript app shell is re-rendered with a locally installed Chrome, Edge or Chromium (headless, behind fresh-web's address guard; see [SECURITY.md](../SECURITY.md)). No browser found, or an enterprise policy sets its proxy (`doctor` says which): read as before. Never under `include_domains` / `exclude_domains`. Fetch and render together stay within `FRESH_WEB_TIMEOUT`. A render that did not finish loading (time limit, unanswered request) is noted as possibly incomplete and not cached. `off`: never start a browser. |
| `FRESH_WEB_BROWSER` | discovered | path to an executable | Browser for `FRESH_WEB_RENDER=auto`. Default: Chrome, Edge, Chromium in their standard install locations, then on `PATH`. On Windows it must be an `.exe`. A proxy policy of any Chromium-family browser (Chrome, Chromium, Edge, Brave, Vivaldi) disables rendering whichever browser this names. |
| `FRESH_WEB_RENDER_MAX_MEM_MB` | `2048` | 0, 256-1048576 | Windows: the memory (commit) the browser's whole process tree may use for one render; a page that needs more fails the render with a note. `0`: no cap; smaller values are raised to 256. No effect on macOS / Linux (see [SECURITY.md](../SECURITY.md)). |
| `FRESH_WEB_CACHE` | `1` | boolean | Enable the on-disk cache. |
| `FRESH_WEB_CACHE_DIR` | per-user cache dir | path | Windows: `%LOCALAPPDATA%\fresh-web\Cache`; macOS: `~/Library/Caches/fresh-web`; Linux: `$XDG_CACHE_HOME/fresh-web` or `~/.cache/fresh-web`. Use an empty or new directory: fresh-web marks it (`.fresh-web-cache`) and only ever deletes its own `<namespace>/<40 hex>.json` files. A non-empty directory without the marker, or a symlink, is refused and the default is used (see `doctor`). |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | 1-100000 | Cache size bound (old entries are pruned). |
| `FRESH_WEB_READ_TTL` | `3600` | 0-2592000 seconds | How long a read page is served from cache (0 disables). |
| `FRESH_WEB_SEARCH_TTL` | `900` | 0-604800 seconds | How long search results are cached (`freshness=day` is capped at 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | 0-30 seconds | Minimum gap between request starts to the same host. |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | string | User-Agent sent with requests. `robots.txt` is always matched for the product token `fresh-web` (its own group, else `*`), whatever this is set to. |
| `FRESH_WEB_REGION` | unset (`auto`) | locale such as `de-DE`, or `auto` | Search region and `Accept-Language`. Unset or `auto`: `Accept-Language` is `en-US` and each search uses the region of the query's language when it is clear (`ru-RU` for Russian, `ja-JP` for Japanese, `de-DE` for a German question; see the README), else `en-US`. A set locale is used for every query; `de_DE` reads as `de-DE`, `zh-Hant-TW` as `zh-TW`, a bare language as its main country (`de` -> `de-DE`); `wt-wt` is DuckDuckGo's no-region (Bing then gets no market, news and `Accept-Language` en-US). An unusable value means `auto`, and `doctor` says so. |
| `FRESH_WEB_WIKI_LANG` | language part of region | e.g. `de` | Wikipedia language edition for Latin-script queries (a question that reads as French, Spanish, Portuguese, German, Italian, Turkish or Polish goes to that edition); queries in another script (Cyrillic, CJK, Arabic, Hebrew, Greek, Devanagari, Thai) go to that script's edition. |
| `FRESH_WEB_BACKENDS` | empty (all) | comma list | Allow-list of backend names. |
| `FRESH_WEB_DISABLE_BACKENDS` | empty | comma list | Deny-list of backend names (e.g. `google-news`). |
| `BRAVE_API_KEY` | empty | key | Adds Brave Search as an extra backend. |
| `TAVILY_API_KEY` | empty | key | Adds Tavily as an extra backend. |
| `FRESH_WEB_SEARXNG_URL` (or `SEARXNG_URL`) | empty | URL | Adds your SearXNG instance (may be on a private address). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | boolean | Flag instruction-like lines in output. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Python log level | Logs go to stderr. |
