# How fresh-web compares

[English](comparison.md) | [Русский](comparison.ru.md) | [Back to README](../README.md)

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
| JavaScript rendering | Fallback only: empty app shells, with a locally installed Chrome/Edge behind the same address guard | No | n/a | Hosted extraction | Hosted | Yes | No |
| Runtime dependencies | None (stdlib, Python 3.9+) | Python/Node package | Node package | Hosted service | Hosted service | Hosted service or self-host | Package-dependent |

When another tool is the better pick: you need interactive or logged-in JavaScript pages, a large commercial index, or SLAs
(use a hosted service); you only need to fetch known URLs (the reference fetch server is simpler).
