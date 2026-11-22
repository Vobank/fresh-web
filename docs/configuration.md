# Configuration

[English](configuration.md) | [Русский](configuration.ru.md) | [Back to README](../README.md)

Everything is optional and read from environment variables. Out-of-range numbers are clamped to the range shown.
For the plugin, set them in the environment Claude Code starts from; for `claude mcp add`, pass them with `-e`.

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
